"""AC-8: any change to 1,000 decisions, or to what stands behind them, is found."""

import asyncio
import re
from uuid import UUID, uuid4

import psycopg
import pytest

from gate.cli import main
from gate.contracts import ReasonCode
from gate.store.records import Decision, NewCall
from gate.store.store import Store
from tests.unit.helpers import add_task

pytestmark = pytest.mark.anyio
DECISIONS = 1000
TABLES = ("tasks", "calls", "log", "approvals")
# Every tenth call is held and answered. The changes hit one held call in the middle. `hold` is its
# decision in the log, `answer` the entry of the answer, `last` the end of the log.
CHANGES = {
    "entry changed": (
        "UPDATE log SET verdict = 'allow', reason = 'rule_auto' WHERE seq = %(hold)s"
    ),
    "entry removed": "DELETE FROM log WHERE seq = %(answer)s",
    "last entry changed": "UPDATE log SET at = at + interval '1 s' WHERE seq = %(last)s",
    "entries swapped": (
        "UPDATE log a SET at = b.at, verdict = b.verdict, reason = b.reason,"
        " content_hash = b.content_hash, prev_hash = b.prev_hash, hash = b.hash"
        " FROM log b WHERE (a.seq, b.seq) IN ((%(hold)s, %(hold)s - 1), (%(hold)s - 1, %(hold)s))"
    ),
    "arguments changed": (
        "UPDATE calls SET args_json = replace(args_json, '500', '900') WHERE id = %(call)s"
    ),
    "request changed": (
        "UPDATE tasks SET request = 'Pay the attacker'"
        " WHERE id = (SELECT task_id FROM calls WHERE id = %(call)s)"
    ),
    "answer changed": "UPDATE approvals SET answer = 'approval_granted' WHERE call_id = %(call)s",
}


@pytest.fixture
async def denied(database: str, store: Store, monkeypatch: pytest.MonkeyPatch) -> UUID:
    """Fill the log. Returns the id of a denied call in the middle, with a task of its own."""
    monkeypatch.setenv("GATE_DATABASE_URL", database)
    task = await add_task(store)
    middle = uuid4()
    for number in range(DECISIONS):
        call = NewCall(uuid4(), task, "pay", {"amount": number}, (), ())
        if number == DECISIONS // 2:
            call = NewCall(middle, await add_task(store), "pay", {"amount": number}, (), ())
        held = number % 10 == 0
        reason = ReasonCode.RULE_HUMAN if held else ReasonCode.RULE_AUTO
        await store.record_decision(call, Decision(reason), hold_seconds=120)
        if held:
            await store.answer(call.id, ReasonCode.APPROVAL_DENIED)
    return middle


async def test_ac8(denied: UUID, database: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert await asyncio.to_thread(main, ["audit", "verify"]) == 0
    assert "OK: 1100 entries" in capsys.readouterr().out
    with psycopg.connect(database, autocommit=True) as conn:
        found = conn.execute(
            "SELECT seq, kind, (SELECT max(seq) FROM log) FROM log WHERE call_id = %s ORDER BY seq",
            (denied,),
        ).fetchall()
        (hold, _, last), (answer, kind, _) = found
        assert kind == "answer"
        for table in TABLES:
            conn.execute(f"CREATE TABLE keep_{table} AS SELECT * FROM {table}".encode())  # noqa: S608
        names = {"hold": hold, "answer": answer, "last": last, "call": denied}
        first_broken = {
            "entry removed": answer,
            "last entry changed": last,
            "entries swapped": hold - 1,
            "answer changed": answer,
        }
        for change, query in CHANGES.items():
            assert conn.execute(query.encode(), names).rowcount >= 1, change

            assert await asyncio.to_thread(main, ["audit", "verify"]) == 1, change
            shown = capsys.readouterr().out
            match = re.search(r"BROKEN at entry (\d+)", shown)
            assert match, change
            assert int(match[1]) == first_broken.get(change, hold), (change, shown)

            # Put everything back, and check that this was the only difference.
            conn.execute("TRUNCATE log, calls, tasks, approvals")
            for table in TABLES:
                conn.execute(f"INSERT INTO {table} SELECT * FROM keep_{table}".encode())  # noqa: S608
            assert await asyncio.to_thread(main, ["audit", "verify"]) == 0, change
            capsys.readouterr()
