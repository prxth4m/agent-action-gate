"""Check and read the log."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from psycopg.rows import DictRow

from gate.contracts import VERDICT_OF, ReasonCode, Verdict
from gate.store.chain import GENESIS, answer_content, decision_content, entry_hash
from gate.store.records import ForwardState
from gate.store.session import Connection, connect
from gate.store.store import LONGEST_HOLD

_OPTIONS = "-c timezone=UTC -c default_transaction_read_only=on"
_ENTRIES = """
    SELECT l.*, c.task_id, c.seq AS call_seq, c.tool, c.args_json, c.masked_json, c.origins_json,
           c.forward_state, t.request, t.policy, t.tools_json, t.expires_at,
           a.decision_seq, a.deadline, a.answer, a.answered_at
    FROM log l
    LEFT JOIN calls c ON c.id = l.call_id
    LEFT JOIN tasks t ON t.id = c.task_id
    LEFT JOIN approvals a ON a.call_id = l.call_id
    ORDER BY l.seq
"""
_BLOCKED = frozenset({ForwardState.BLOCKED})
_WAITING = frozenset({ForwardState.WAITING})
_AFTER_ALLOW = frozenset(
    {ForwardState.FORWARDING, ForwardState.DONE, ForwardState.FAILED}
    | {ForwardState.NOT_FORWARDED, ForwardState.UNKNOWN}
)
# Rows that must have an entry in the log. They reveal entries cut off at the end.
_WITHOUT_ENTRY = """
    SELECT c.id::text AS call_id, 'decision' AS kind FROM calls c
    WHERE NOT EXISTS (SELECT 1 FROM log WHERE call_id = c.id AND kind = 'decision')
    UNION ALL
    SELECT a.call_id::text, 'answer' FROM approvals a
    WHERE a.answer IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM log WHERE call_id = a.call_id AND kind = 'answer')
    ORDER BY 1 LIMIT 1
"""


@dataclass(frozen=True, slots=True)
class Verified:
    entries: int
    head: bytes
    broken_at: int | None = None
    problem: str | None = None


async def verify(dsn: str, saved_head: tuple[int, bytes] | None = None) -> Verified:
    """Recompute the chain and compare it with the rows it talks about, on one snapshot.

    `saved_head` is an earlier answer of `head`. With it, a rebuilt or shortened log is found too.
    """
    async with await connect(dsn, options=_OPTIONS) as conn, conn.transaction():
        await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        head, count = GENESIS, 0
        impossible: Verified | None = None
        async for row in _stream(conn):
            expected = count + 1
            if row["seq"] != expected:
                problem = f"entry {expected} is missing, the next one is {row['seq']}"
                return Verified(count, head, expected, problem)
            broken = _problem(row, head)
            if broken is not None:
                return Verified(count, head, expected, broken)
            head, count = row["hash"], expected
            if saved_head and saved_head[0] == count and saved_head[1] != head:
                return Verified(count, head, count, "it is not the entry whose hash was saved")
            if impossible is None and (wrong := _state_problem(row)):
                impossible = Verified(count, head, count, wrong)
        if impossible:
            return impossible
        missing = await (await conn.execute(_WITHOUT_ENTRY)).fetchone()
        if missing is not None:
            problem = f"the {missing['kind']} for call {missing['call_id']} is missing"
            return Verified(count, head, count + 1, problem)
        if saved_head and saved_head[0] > count:
            cut = f"the log ends here, but entry {saved_head[0]} was saved"
            return Verified(count, head, count + 1, cut)
        return Verified(count, head)


async def _stream(conn: Connection) -> AsyncIterator[DictRow]:
    async with conn.cursor(name="log_entries") as cursor:
        await cursor.execute(_ENTRIES)
        async for row in cursor:
            yield row


def _problem(row: dict[str, Any], prev_hash: bytes) -> str | None:
    if row["prev_hash"] != prev_hash:
        return "it does not follow the entry before it"
    fields = ("at", "kind", "verdict", "reason", "shadow", "score", "model_version", "content_hash")
    computed = entry_hash(
        seq=row["seq"],
        call_id=str(row["call_id"]),
        gate_id=str(row["gate_id"]),
        prev_hash=prev_hash,
        **{name: row[name] for name in fields},
    )
    if row["hash"] != computed:
        return "the entry was changed"
    if row["tool"] is None or row["request"] is None:
        return "its call or task is missing"
    if row["kind"] == "answer":
        return _answer_problem(row)
    content = decision_content(
        task_id=str(row["task_id"]),
        **{
            name: row[name]
            for name in ("request", "policy", "tools_json", "call_seq", "tool")
            + ("args_json", "masked_json", "origins_json", "expires_at")
        },
    )
    if row["content_hash"] != content:
        return "the request, policy, tools, call or arguments behind it were changed"
    waits = row["verdict"] == Verdict.HOLD and not row["shadow"]
    if waits != (row["decision_seq"] == row["seq"]):
        return "its approval row is missing or does not belong to it"
    return None


def _state_problem(row: dict[str, Any]) -> str | None:
    """Compare a decision with what is not part of the chain, because it changes later."""
    if row["kind"] != "decision":
        return None
    states = _BLOCKED
    if row["verdict"] == Verdict.ALLOW or row["shadow"]:
        states = _AFTER_ALLOW
    elif row["verdict"] == Verdict.HOLD and row["answer"] is None:
        if row["deadline"] > min(row["at"] + LONGEST_HOLD, row["expires_at"]):
            return "the deadline of its call was moved"
        states = _WAITING
    elif row["answer"] == ReasonCode.APPROVAL_GRANTED:
        states = _AFTER_ALLOW | {ForwardState.APPROVED}
    if row["forward_state"] not in states:
        return f"its call cannot be in the state '{row['forward_state']}'"
    return None


def _answer_problem(row: dict[str, Any]) -> str | None:
    if row["answer"] is None:
        return "the person's answer behind it was removed"
    content = answer_content(
        answer=row["answer"], answered_at=row["answered_at"], deadline=row["deadline"]
    )
    if row["content_hash"] != content or row["answer"] != row["reason"]:
        return "the answer or deadline behind it was changed"
    if VERDICT_OF[ReasonCode(row["reason"])] != row["verdict"]:
        return "its verdict does not fit its reason"
    return None


async def head(dsn: str) -> tuple[int, bytes]:
    async with await connect(dsn, options=_OPTIONS) as conn:
        cursor = await conn.execute("SELECT seq, hash FROM log ORDER BY seq DESC LIMIT 1")
        row = await cursor.fetchone()
        return (row["seq"], row["hash"]) if row else (0, GENESIS)


async def entries(dsn: str, *, limit: int) -> list[dict[str, Any]]:
    """The latest entries, oldest first."""
    async with await connect(dsn, options=_OPTIONS) as conn:
        cursor = await conn.execute(
            "SELECT l.seq, l.at, l.kind, l.call_id, c.task_id, c.tool, l.verdict, l.reason,"
            " l.shadow, l.score, l.model_version, c.forward_state"
            " FROM log l JOIN calls c ON c.id = l.call_id ORDER BY l.seq DESC LIMIT %s",
            (limit,),
        )
        return list(reversed(await cursor.fetchall()))
