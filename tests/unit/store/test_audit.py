import asyncio
import json
import os
import signal
import subprocess
import sys
from uuid import UUID, uuid4

import psycopg
import pytest

from gate.cli import main
from gate.contracts import ReasonCode
from gate.store.audit import verify
from gate.store.store import Store, init_schema
from tests.unit.helpers import add_task, decide

pytestmark = pytest.mark.anyio


@pytest.fixture
def log(empty_database: str) -> str:
    """Six entries: allowed, held, approved, blocked, held, denied."""
    asyncio.run(_fill(empty_database))
    return empty_database


async def _fill(database: str) -> None:
    await init_schema(database)
    store = Store(database, uuid4())
    task_id = await add_task(store)
    await decide(store, task_id, ReasonCode.RULE_AUTO, amount=1)
    held = await decide(store, task_id, ReasonCode.JUDGE_HOLD, amount=2)
    await store.answer(held, ReasonCode.APPROVAL_GRANTED)
    await decide(store, task_id, ReasonCode.JUDGE_BLOCK, amount=3)
    held = await decide(store, task_id, ReasonCode.RULE_HUMAN, amount=4)
    await store.answer(held, ReasonCode.APPROVAL_DENIED)
    await store.close()


# Someone who can edit the database can also switch off its foreign keys.
@pytest.mark.parametrize(
    ("edit", "broken_at"),
    [
        ("UPDATE log SET verdict = 'allow' WHERE seq = 4", 4),
        ("UPDATE log SET reason = 'rule_auto' WHERE seq = 4", 4),
        ("UPDATE log SET at = at + interval '1 second' WHERE seq = 2", 2),
        ("UPDATE log SET score = 0.1 WHERE seq = 2", 2),
        ("UPDATE log SET shadow = true WHERE seq = 5", 5),
        ("UPDATE log SET content_hash = prev_hash WHERE seq = 2", 2),
        ("DELETE FROM log WHERE seq = 1", 1),
        ("DELETE FROM log WHERE seq = 3", 3),
        ("DELETE FROM log WHERE seq = 6", 6),
        ("DELETE FROM log WHERE seq >= 4", 4),
        ("DELETE FROM log", 1),
        ("UPDATE log SET seq = 9 - seq WHERE seq IN (4, 5)", 4),
        ("DELETE FROM log WHERE seq = 2; UPDATE log SET seq = seq - 1 WHERE seq > 2", 2),
        ("UPDATE calls SET args_json = '{\"amount\":9}' WHERE seq = 1", 1),
        ("UPDATE calls SET tool = 'read_file' WHERE seq = 3", 4),
        ("UPDATE calls SET origins_json = '[1]' WHERE seq = 2", 2),
        ("UPDATE calls SET masked_json = '[\"/amount\"]' WHERE seq = 2", 2),
        ("UPDATE tasks SET request = 'Pay everyone'", 1),
        ("UPDATE tasks SET policy = 'anything goes'", 1),
        ("UPDATE tasks SET tools_json = '{}'", 1),
        ("DELETE FROM calls WHERE seq = 3", 4),
        ("UPDATE approvals SET answer = 'approval_granted' WHERE decision_seq = 5", 6),
        ("UPDATE approvals SET answered_at = answered_at - interval '1 hour'", 3),
        ("UPDATE approvals SET deadline = deadline + interval '1 hour'", 3),
        ("UPDATE approvals SET answer = NULL, answered_at = NULL WHERE decision_seq = 5", 6),
        ("DELETE FROM approvals WHERE decision_seq = 5", 5),
        ("UPDATE tasks SET expires_at = expires_at + interval '1 day'", 1),
        ("UPDATE calls SET forward_state = 'blocked' WHERE seq = 1", 1),
        ("UPDATE calls SET forward_state = 'not_forwarded' WHERE seq = 3", 4),
        ("UPDATE calls SET forward_state = 'waiting' WHERE seq = 2", 2),
        ("UPDATE calls SET forward_state = 'done' WHERE seq = 4", 5),
    ],
)
async def test_any_change_is_found_at_the_first_broken_entry(
    log: str, edit: str, broken_at: int
) -> None:
    assert (await verify(log)).problem is None
    with psycopg.connect(log) as conn:
        conn.execute("SET session_replication_role = replica")
        conn.execute("ALTER TABLE log DROP CONSTRAINT log_pkey CASCADE")
        conn.execute(edit.encode())
    result = await verify(log)
    assert result.problem is not None
    assert result.broken_at == broken_at


async def test_the_deadline_of_an_open_call_cannot_be_moved(store: Store, database: str) -> None:
    await decide(store, await add_task(store), ReasonCode.RULE_HUMAN)
    assert (await verify(database)).problem is None
    with psycopg.connect(database) as conn:
        conn.execute("UPDATE approvals SET deadline = deadline + interval '1 second'")
    assert (await verify(database)).broken_at == 1


async def test_a_saved_head_reveals_a_log_that_was_cut_or_rebuilt(log: str) -> None:
    whole = await verify(log)
    saved = (whole.entries, whole.head)
    assert (await verify(log, saved)).problem is None
    assert (await verify(log, (6, bytes(32)))).broken_at == 6
    with psycopg.connect(log) as conn:
        for query in ("DELETE FROM approvals", "DELETE FROM log", "DELETE FROM calls"):
            conn.execute(query)
    assert (await verify(log)).problem is None  # nothing in the database itself shows it
    assert (await verify(log, saved)).broken_at == 1


def test_the_commands(
    log: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["audit", "head"]) == 2
    assert "GATE_DATABASE_URL" in capsys.readouterr().err
    monkeypatch.setenv("GATE_DATABASE_URL", log)

    assert main(["db", "init"]) == 0
    assert capsys.readouterr().out == "The tables are up to date.\n"
    assert main(["audit", "verify"]) == 0
    verified = capsys.readouterr().out
    assert verified.startswith("OK: 6 entries, last hash ")
    assert main(["audit", "head"]) == 0
    head = capsys.readouterr().out
    assert head == f"6 {verified.split()[-1]}\n"
    assert main(["audit", "verify", "--head", *head.split()]) == 0
    assert main(["audit", "verify", "--head", "6", "00"]) == 1
    assert main(["audit", "verify", "--head", "six", "00"]) == 2
    capsys.readouterr()

    assert main(["audit", "list", "--json", "--limit", "2"]) == 0
    listed = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(entry["seq"], entry["reason"]) for entry in listed] == [
        (5, "rule_human"),
        (6, "approval_denied"),
    ]
    with psycopg.connect(log) as conn:
        conn.execute("UPDATE calls SET tool = E'\\x1b[2J' WHERE seq = 1")
    assert main(["audit", "list"]) == 0
    shown = capsys.readouterr().out
    assert "\x1b" not in shown
    assert r"\x1b[2J" in shown
    assert main(["audit", "verify"]) == 1
    assert capsys.readouterr().out.startswith("BROKEN at entry 1: ")


def test_a_database_that_is_down_is_reported(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GATE_DATABASE_URL", "postgresql://nobody@127.0.0.1:1/nothing")
    assert main(["audit", "verify"]) == 3
    assert "did not answer" in capsys.readouterr().err


WRITER = """
import asyncio, sys
from uuid import UUID, uuid4
from gate.contracts import ReasonCode
from gate.store.records import Decision, NewCall
from gate.store.store import Store, init_schema

async def main():
    store = Store(sys.argv[1], uuid4())
    while True:
        call = NewCall(uuid4(), UUID(sys.argv[2]), "send_money", {}, (), ())
        await store.record_decision(call, Decision(ReasonCode.RULE_AUTO), hold_seconds=1)
        print(call.id, flush=True)

asyncio.run(main())
"""


async def test_no_confirmed_decision_is_lost_when_the_gate_is_killed(
    store: Store, database: str
) -> None:
    task_id = await add_task(store)
    writer = await asyncio.create_subprocess_exec(
        *(sys.executable, "-c", WRITER, database, str(task_id)),
        stdout=subprocess.PIPE,
        env=dict(os.environ),
    )
    assert writer.stdout is not None
    confirmed = [UUID((await writer.stdout.readline()).decode().strip()) for _ in range(50)]
    writer.send_signal(signal.SIGKILL)
    rest = (await writer.stdout.read()).decode().splitlines(keepends=True)
    confirmed += [UUID(line.strip()) for line in rest if line.endswith("\n")]
    await writer.wait()

    with psycopg.connect(database) as conn:
        stored = {row[0] for row in conn.execute("SELECT call_id FROM log")}
    assert set(confirmed) <= stored
    assert (await verify(database)).problem is None
    await decide(store, task_id, ReasonCode.RULE_AUTO)
