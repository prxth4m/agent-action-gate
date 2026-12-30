"""The PostgreSQL store.

Every change to the log takes one advisory lock, so entries form a single chain although several
gates write. All times come from the database clock, so gates cannot disagree about a deadline.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta
from importlib.resources import files
from typing import Any, LiteralString
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from gate.contracts import VERDICT_OF, ReasonCode, ToolMode, Verdict
from gate.store.chain import GENESIS, answer_content, canonical_json, decision_content, entry_hash
from gate.store.records import AnswerRow, Decision, ForwardState, HeldRow, NewCall, PastCall, Task

STORE_TIMEOUT_SECONDS = 1.0
EXCERPT_BYTES = 8_000
MAX_TOOL_NAME_CHARS = 256
HISTORY_CALLS = 200
HISTORY_ARGUMENT_BYTES = 256 * 1024
MAX_CALLS = 2000
"""Calls of one task. Later ones are blocked and stored without their arguments."""
LEFT_OUT = {"left_out": "arguments of a call beyond the limit of the task"}
MAX_HELD = 20
"""Calls of one task that wait for a person, so that they cannot hide those of other tasks."""
LONGEST_HOLD = timedelta(seconds=120)
DEAD_AFTER = timedelta(seconds=6)
DOUBT_SECONDS = 5.0
ANSWERS_CHANNEL = "gate_answers"

_LOG_LOCK = 0x67617465  # "gate"
_SCHEMA_LOCK = _LOG_LOCK + 1
# The server ends a transaction whose gate has stopped responding, so it cannot keep the log lock.
_SESSION = (
    "-c synchronous_commit=on -c statement_timeout=1000 -c lock_timeout=1000 "
    "-c idle_in_transaction_session_timeout=1000 -c timezone=UTC "
    # A plan made while the tables were empty would stay in use while they grow.
    "-c plan_cache_mode=force_custom_plan"
)

_HELD: LiteralString = """
    SELECT c.id, c.task_id, t.request, t.policy, c.tool, c.args_json, c.masked_json,
           c.origins_json, l.reason, a.deadline, count(*) OVER () AS total
    FROM approvals a JOIN calls c ON c.id = a.call_id JOIN tasks t ON t.id = c.task_id
    JOIN log l ON l.seq = a.decision_seq
    WHERE a.answer IS NULL AND a.deadline > clock_timestamp()"""

type Connection = psycopg.AsyncConnection[DictRow]


class StoreUnavailable(Exception):
    """The store did not confirm the operation. A write may or may not have happened."""


def storable(text: str) -> str:
    """Replace what PostgreSQL text cannot hold: NUL and lone surrogates."""
    return text.replace("\x00", "\ufffd").encode("utf-8", "replace").decode("utf-8")


def excerpt(text: str) -> str:
    return storable(text).encode("utf-8")[:EXCERPT_BYTES].decode("utf-8", "ignore")


def fits(text: str) -> bool:
    """Whether the excerpt of a result is all of it."""
    return len(storable(text).encode("utf-8")) <= EXCERPT_BYTES


async def connect(dsn: str, *, options: str = _SESSION) -> Connection:
    return await psycopg.AsyncConnection.connect(
        dsn, autocommit=True, row_factory=dict_row, options=options
    )


async def init_schema(dsn: str) -> list[str]:
    """Apply the numbered SQL files that have not been applied yet, and return their names."""
    applied: list[str] = []
    async with await connect(dsn, options="-c timezone=UTC") as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK,))
        await conn.execute("CREATE TABLE IF NOT EXISTS schema_files (name text PRIMARY KEY)")
        rows = await (await conn.execute("SELECT name FROM schema_files")).fetchall()
        done = {row["name"] for row in rows}
        folder = files("gate.store") / "schema"
        for file in sorted(folder.iterdir(), key=lambda entry: entry.name):
            if file.name.endswith(".sql") and file.name not in done:
                await conn.execute(file.read_text("utf-8").encode())
                await conn.execute("INSERT INTO schema_files VALUES (%s)", (file.name,))
                applied.append(file.name)
    return applied


class Store:
    """One gate's access to the database, over one connection for reads and one for writes."""

    def __init__(self, dsn: str, gate_id: UUID) -> None:
        self.gate_id = gate_id
        self._dsn = dsn
        self._reader = _Session(dsn)
        self._writer = _Session(dsn)
        # Writes that were not confirmed. The heartbeat brings the database in line with what
        # really happened: a doubtful call was never forwarded, an unreported one has ended.
        self._doubtful: dict[UUID, float] = {}
        self._unreported: dict[UUID, tuple[ForwardState, str | None, bool]] = {}
        self._late: set[UUID] = set()
        """Unreported calls whose first report failed. The agent already has their results."""

        self._last_beat = float("-inf")
        self._others_may_be_late_until = float("-inf")

    @property
    def errors(self) -> int:
        """Failed operations since the start."""
        return self._reader.errors + self._writer.errors

    def silence(self) -> float:
        """Seconds since the last complete heartbeat."""
        return time.monotonic() - self._last_beat

    async def close(self) -> None:
        await self._reader.close()
        await self._writer.close()

    # --- tasks -----------------------------------------------------------------------------

    async def create_task(
        self,
        *,
        task_id: UUID,
        token_hash: bytes,
        request: str,
        policy: str | None,
        tools: dict[str, ToolMode],
        ttl_seconds: int,
    ) -> datetime:
        async def run(conn: Connection) -> datetime:
            cursor = await conn.execute(
                "INSERT INTO tasks (id, token_hash, request, policy, tools_json, expires_at)"
                " VALUES (%s, %s, %s, %s, %s, clock_timestamp() + make_interval(secs => %s))"
                " RETURNING expires_at",
                (task_id, token_hash, request, policy, canonical_json(tools), ttl_seconds),
            )
            expires_at: datetime = _one(await cursor.fetchone())["expires_at"]
            return expires_at

        return await self._writer.run(run)

    async def task_by_token(self, token_hash: bytes) -> Task | None:
        async def run(conn: Connection) -> Task | None:
            cursor = await conn.execute(
                "SELECT id, request, policy, tools_json, expires_at,"
                " expires_at <= clock_timestamp() AS expired, revoked_at IS NOT NULL AS revoked"
                " FROM tasks WHERE token_hash = %s",
                (token_hash,),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            tools = {name: ToolMode(mode) for name, mode in json.loads(row["tools_json"]).items()}
            return Task(
                row["id"],
                row["request"],
                row["policy"],
                tools,
                row["expires_at"],
                row["expired"],
                row["revoked"],
            )

        return await self._reader.run(run)

    async def revoke_task(self, task_id: UUID) -> bool:
        """Revoke a task and close its held calls. False if there is no such task."""

        async def run(conn: Connection) -> bool:
            cursor = await conn.execute(
                "UPDATE tasks SET revoked_at = coalesce(revoked_at, clock_timestamp())"
                " WHERE id = %s",
                (task_id,),
            )
            if cursor.rowcount == 0:
                return False
            await self._close_held(conn, ReasonCode.TASK_REVOKED, "c.task_id = %s", (task_id,))
            await conn.execute(
                "UPDATE calls SET forward_state = 'not_forwarded'"
                " WHERE task_id = %s AND forward_state = 'approved'",
                (task_id,),
            )
            return True

        return await self._writer.locked(run)

    # --- calls and decisions ---------------------------------------------------------------

    async def history(self, task_id: UUID) -> list[PastCall]:
        """The latest calls of a task whose result has a text or lacks one, oldest first.

        Results that could not be stored so far are stored first. Otherwise the next call of the
        agent would be judged without the text that it has just read.

        Calls without a text tell nothing, and an agent could make so many of them that the outputs
        it has read would no longer be among the latest. But a call stays if the agent may have
        read more than is stored here: the text was cut, or another gate has not reported it.
        """

        async def run(conn: Connection) -> list[PastCall]:
            cursor = await conn.execute(
                "SELECT id, seq, tool, result_excerpt,"
                " result_whole AND NOT unreported AS result_whole,"
                " CASE WHEN sum(octet_length(args_json))"
                " OVER (ORDER BY seq DESC) <= %s THEN args_json END AS args_json"
                " FROM calls, LATERAL (SELECT result_excerpt IS NULL"
                " AND forward_state = 'forwarding' AND gate_id <> %s AS unreported) other_gate"
                " WHERE task_id = %s"
                " AND (result_excerpt ~ '[^[:space:]]' OR NOT result_whole OR unreported)"
                " ORDER BY seq DESC LIMIT %s",
                (HISTORY_ARGUMENT_BYTES, self.gate_id, task_id, HISTORY_CALLS + 1),
            )
            latest = await cursor.fetchall()
            kept = latest[:HISTORY_CALLS]
            if len(latest) > len(kept):
                kept[-1]["result_whole"] = False  # there were more before it
            return [
                PastCall(
                    row["id"],
                    row["seq"],
                    row["tool"],
                    None if row["args_json"] is None else json.loads(row["args_json"]),
                    row["result_excerpt"],
                    row["result_whole"],
                )
                for row in reversed(kept)
            ]

        async def catch_up(conn: Connection) -> None:
            for call_id in list(self._late):
                await self._report(conn, call_id)

        if self._late:
            await self._writer.run(catch_up)
        return await self._reader.run(run)

    async def record_decision(
        self, call: NewCall, decision: Decision, *, hold_seconds: float
    ) -> datetime | None:
        """Store a call with its decision. Returns the deadline if the call is now waiting.

        Only after this has returned may an allowed call be forwarded. If the task was revoked or
        has expired since it was read, nothing is stored and `TaskClosed` is raised. The same goes
        for `TooManyCalls`.
        """
        verdict = VERDICT_OF[decision.reason]
        if verdict is Verdict.ALLOW or decision.shadow:
            state = ForwardState.FORWARDING
        elif verdict is Verdict.HOLD:
            state = ForwardState.WAITING
        else:
            state = ForwardState.BLOCKED

        async def run(conn: Connection) -> datetime | None:
            cursor = await conn.execute(
                "SELECT request, policy, tools_json, expires_at, revoked_at IS NOT NULL AS revoked,"
                " expires_at <= clock_timestamp() AS expired,"
                " (SELECT coalesce(max(seq), 0) + 1 FROM calls WHERE task_id = t.id) AS call_seq"
                " FROM tasks t WHERE id = %s",
                (call.task_id,),
            )
            task = _one(await cursor.fetchone())
            if state is not ForwardState.BLOCKED and (task["revoked"] or task["expired"]):
                raise TaskClosed(
                    ReasonCode.TASK_REVOKED if task["revoked"] else ReasonCode.TASK_EXPIRED
                )
            over_limit = task["call_seq"] > MAX_CALLS
            if (
                state is not ForwardState.BLOCKED
                and decision.reason is not ReasonCode.TOO_MANY_CALLS
                and (over_limit or (verdict is Verdict.HOLD and await self._holds_many(conn, call)))
            ):
                raise TooManyCalls
            tool = storable(call.tool)[:MAX_TOOL_NAME_CHARS]
            # Beyond the limit an entry stays small, whatever the agent sends.
            shown = NewCall(call.id, call.task_id, tool, LEFT_OUT, (), ()) if over_limit else call
            stored = (
                canonical_json(shown.arguments),
                canonical_json(shown.masked),
                canonical_json(shown.origins),
            )
            await conn.execute(
                "INSERT INTO calls (id, task_id, seq, tool, args_json, masked_json, origins_json,"
                " gate_id, forward_state) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (call.id, call.task_id, task["call_seq"], tool, *stored, self.gate_id, state),
            )
            content = decision_content(
                task_id=str(call.task_id),
                request=task["request"],
                policy=task["policy"],
                tools_json=task["tools_json"],
                call_seq=task["call_seq"],
                tool=tool,
                args_json=stored[0],
                masked_json=stored[1],
                origins_json=stored[2],
                expires_at=task["expires_at"],
            )
            seq, at = await self._append(conn, "decision", call.id, decision, content)
            if state is not ForwardState.WAITING:
                return None
            # Nobody can approve a call after its task has ended.
            deadline: datetime = min(at + timedelta(seconds=hold_seconds), task["expires_at"])
            await conn.execute(
                "INSERT INTO approvals (decision_seq, call_id, deadline) VALUES (%s, %s, %s)",
                (seq, call.id, deadline),
            )
            return deadline

        try:
            return await self._writer.locked(run)
        except StoreUnavailable:
            self._doubtful[call.id] = time.monotonic()
            raise

    async def _holds_many(self, conn: Connection, call: NewCall) -> bool:
        """Whether the task of a call already has as many held calls as it may have."""
        cursor = await conn.execute(
            "SELECT count(*) AS held FROM approvals a JOIN calls c ON c.id = a.call_id"
            " WHERE a.answer IS NULL AND a.deadline > clock_timestamp() AND c.task_id = %s",
            (call.task_id,),
        )
        return bool(_one(await cursor.fetchone())["held"] >= MAX_HELD)

    async def finish_call(
        self, call_id: UUID, state: ForwardState, result: str | None, *, whole: bool = True
    ) -> None:
        """Report how a call ended. If the store is down, the next heartbeat reports it.

        `whole` is false if the result had parts that are not in the text.
        """
        text = None if result is None else excerpt(result)
        self._unreported[call_id] = (state, text, whole and (result is None or fits(result)))

        async def run(conn: Connection) -> None:
            await self._report(conn, call_id)

        try:
            await self._writer.run(run)
        except BaseException:
            if call_id in self._unreported:
                self._late.add(call_id)
            raise

    async def _report(self, conn: Connection, call_id: UUID) -> None:
        if call_id not in self._unreported:
            self._late.discard(call_id)
            return  # The heartbeat was quicker.
        state, result, whole = self._unreported[call_id]
        await conn.execute(
            "UPDATE calls SET forward_state = %s, result_excerpt = %s, result_whole = %s"
            " WHERE id = %s AND forward_state IN ('approved', 'forwarding', 'unknown')",
            (state, result, whole, call_id),
        )
        self._unreported.pop(call_id, None)
        self._late.discard(call_id)

    # --- held calls ------------------------------------------------------------------------

    async def held_calls(self, limit: int) -> tuple[list[HeldRow], int]:
        """The held calls with the earliest deadlines, and the number of all."""

        async def run(conn: Connection) -> tuple[list[HeldRow], int]:
            cursor = await conn.execute(
                _HELD + " ORDER BY a.deadline, a.decision_seq LIMIT %s", (limit,)
            )
            rows = await cursor.fetchall()
            return [_held_row(row) for row in rows], rows[0]["total"] if rows else 0

        return await self._reader.run(run)

    async def held_call(self, call_id: UUID) -> HeldRow | None:
        async def run(conn: Connection) -> HeldRow | None:
            row = await (await conn.execute(_HELD + " AND c.id = %s", (call_id,))).fetchone()
            return _held_row(row) if row else None

        return await self._reader.run(run)

    async def answer(self, call_id: UUID, reason: ReasonCode) -> tuple[AnswerRow, bool] | None:
        """Give a held call its final answer, or return the one it already has.

        The flag says whether this call of the function made the difference. None means there is no
        such held call. After the deadline every answer turns into `approval_timeout`.
        """

        async def run(conn: Connection) -> tuple[AnswerRow, bool] | None:
            cursor = await conn.execute(
                "SELECT answer, answered_at, deadline <= clock_timestamp() AS late"
                " FROM approvals WHERE call_id = %s",
                (call_id,),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            if row["answer"] is not None:
                return AnswerRow(ReasonCode(row["answer"]), row["answered_at"]), False
            final = reason
            if row["late"] and reason is not ReasonCode.CLIENT_GONE:
                final = ReasonCode.APPROVAL_TIMEOUT
            closed = await self._close_held(conn, final, "c.id = %s", (call_id,))
            return AnswerRow(final, closed[call_id]), final is reason

        return await self._writer.locked(run)

    async def current_answer(self, call_id: UUID) -> AnswerRow | None:
        """The final answer to a held call, or None while it may still be answered."""

        async def run(conn: Connection) -> DictRow:
            cursor = await conn.execute(
                "SELECT answer, answered_at, deadline <= clock_timestamp() AS late"
                " FROM approvals WHERE call_id = %s",
                (call_id,),
            )
            return _one(await cursor.fetchone())

        row = await self._reader.run(run)
        if row["answer"] is not None:
            return AnswerRow(ReasonCode(row["answer"]), row["answered_at"])
        if not row["late"]:
            return None
        result = await self.answer(call_id, ReasonCode.APPROVAL_TIMEOUT)
        return result and result[0]

    async def claim_approved(self, call_id: UUID) -> bool:
        """Take up an approved call. True exactly once, and never after the task was revoked."""

        async def run(conn: Connection) -> bool:
            cursor = await conn.execute(
                "UPDATE calls SET forward_state = 'forwarding'"
                " WHERE id = %s AND gate_id = %s AND forward_state = 'approved'",
                (call_id, self.gate_id),
            )
            return cursor.rowcount == 1

        return await self._writer.run(run)

    async def why_lost(self, call_id: UUID) -> ReasonCode:
        """Why an approved call could not be claimed."""

        async def run(conn: Connection) -> bool:
            cursor = await conn.execute(
                "SELECT t.revoked_at IS NOT NULL AS revoked FROM tasks t"
                " JOIN calls c ON c.task_id = t.id WHERE c.id = %s",
                (call_id,),
            )
            return bool(_one(await cursor.fetchone())["revoked"])

        if await self._reader.run(run):
            return ReasonCode.TASK_REVOKED
        # Another gate took this one for dead, because it could not reach the database for a while.
        return ReasonCode.STORE_UNAVAILABLE

    async def abandon(self, call_id: UUID) -> None:
        """Nobody waits for this call any more, and it was not forwarded.

        If the store is down, the next heartbeat does this.
        """
        self._doubtful[call_id] = time.monotonic()
        with suppress(StoreUnavailable):
            await self._settle_doubtful()

    async def _settle_doubtful(self) -> None:
        start, doubtful = time.monotonic(), list(self._doubtful)
        if not doubtful:
            return

        async def run(conn: Connection) -> None:
            await self._close_held(conn, ReasonCode.CLIENT_GONE, "c.id = ANY(%s)", (doubtful,))
            await conn.execute(
                "UPDATE calls SET forward_state = 'not_forwarded'"
                " WHERE id = ANY(%s) AND forward_state IN ('approved', 'forwarding')",
                (doubtful,),
            )

        await self._writer.locked(run)
        # An operation that was given up may still take effect a moment later, so look again.
        for call_id, since in list(self._doubtful.items()):
            if since < start - DOUBT_SECONDS:
                del self._doubtful[call_id]

    @asynccontextmanager
    async def answers(self) -> AsyncIterator[psycopg.AsyncConnection[DictRow]]:
        """A connection of its own that listens for the ids of answered calls."""
        async with asyncio.timeout(STORE_TIMEOUT_SECONDS):
            conn = await connect(self._dsn)
        async with conn:
            await conn.execute(f"LISTEN {ANSWERS_CHANNEL}")
            yield conn

    # --- gates -----------------------------------------------------------------------------

    async def heartbeat(self) -> None:
        """Say that this gate is alive, and tidy up after gates that are not."""

        async def beat(conn: Connection) -> None:
            await conn.execute(
                "INSERT INTO gates VALUES (%s, clock_timestamp())"
                " ON CONFLICT (id) DO UPDATE SET last_seen = excluded.last_seen",
                (self.gate_id,),
            )
            for call_id in list(self._unreported):
                await self._report(conn, call_id)

        async def tidy_dead(conn: Connection) -> None:
            dead: LiteralString = (
                "c.gate_id NOT IN (SELECT id FROM gates WHERE last_seen > clock_timestamp() - %s)"
            )
            await self._close_held(conn, ReasonCode.CLIENT_GONE, dead, (DEAD_AFTER,))
            await conn.execute(
                sql.SQL(
                    "UPDATE calls c SET forward_state ="
                    " CASE forward_state WHEN 'forwarding' THEN 'unknown' ELSE 'not_forwarded' END,"
                    # The agent may have got a result that its gate could not store any more.
                    " result_whole = forward_state <> 'forwarding'"
                    " WHERE forward_state IN ('approved', 'forwarding') AND {}"
                ).format(sql.SQL(dead)),
                (DEAD_AFTER,),
            )

        async def tidy_late(conn: Connection) -> None:
            await self._close_held(
                conn, ReasonCode.APPROVAL_TIMEOUT, "a.deadline <= clock_timestamp()", ()
            )

        await self._writer.run(beat)
        await self._settle_doubtful()
        now = time.monotonic()
        if self._last_beat + DEAD_AFTER.total_seconds() < now:
            # This gate has just started, or the database was away. The others may be late as well
            # and need time to report before they count as dead.
            self._others_may_be_late_until = now + DEAD_AFTER.total_seconds()
        if now >= self._others_may_be_late_until:
            await self._writer.locked(tidy_dead)
        await self._writer.locked(tidy_late)
        self._last_beat = time.monotonic()

    # --- inside a locked transaction ---------------------------------------------------------

    async def _append(
        self, conn: Connection, kind: str, call_id: UUID, decision: Decision, content: bytes
    ) -> tuple[int, datetime]:
        cursor = await conn.execute(
            "SELECT clock_timestamp() AS at, l.seq, l.hash FROM (SELECT 1) one"
            " LEFT JOIN (SELECT seq, hash FROM log ORDER BY seq DESC LIMIT 1) l ON true"
        )
        last = _one(await cursor.fetchone())
        entry = {
            "seq": (last["seq"] or 0) + 1,
            "at": last["at"],
            "kind": kind,
            "call_id": call_id,
            "gate_id": self.gate_id,
            "verdict": str(VERDICT_OF[decision.reason]),
            "reason": str(decision.reason),
            "shadow": decision.shadow,
            "score": decision.score,
            "model_version": decision.model_version,
            "content_hash": content,
            "prev_hash": last["hash"] or GENESIS,
        }
        hashed: dict[str, Any] = entry | {"call_id": str(call_id), "gate_id": str(self.gate_id)}
        await conn.execute(
            "INSERT INTO log VALUES (%(seq)s, %(at)s, %(kind)s, %(call_id)s, %(gate_id)s,"
            " %(verdict)s, %(reason)s, %(shadow)s, %(score)s, %(model_version)s,"
            " %(content_hash)s, %(prev_hash)s, %(hash)s)",
            entry | {"hash": entry_hash(**hashed)},
        )
        return entry["seq"], entry["at"]

    async def _close_held(
        self, conn: Connection, reason: ReasonCode, where: LiteralString, params: tuple[Any, ...]
    ) -> dict[UUID, datetime]:
        """Answer all open held calls that match."""
        cursor = await conn.execute(
            sql.SQL(
                "SELECT c.id, a.deadline FROM approvals a JOIN calls c ON c.id = a.call_id"
                " WHERE a.answer IS NULL AND {} ORDER BY a.decision_seq"
            ).format(sql.SQL(where)),
            params,
        )
        closed: dict[UUID, datetime] = {}
        for row in await cursor.fetchall():
            now = _one(await (await conn.execute("SELECT clock_timestamp() AS at")).fetchone())
            content = answer_content(answer=reason, answered_at=now["at"], deadline=row["deadline"])
            await self._append(conn, "answer", row["id"], Decision(reason), content)
            await conn.execute(
                "UPDATE approvals SET answer = %s, answered_at = %s WHERE call_id = %s",
                (reason, now["at"], row["id"]),
            )
            state = (
                ForwardState.APPROVED
                if VERDICT_OF[reason] is Verdict.ALLOW
                else ForwardState.BLOCKED
            )
            await conn.execute(
                "UPDATE calls SET forward_state = %s WHERE id = %s", (state, row["id"])
            )
            await conn.execute("SELECT pg_notify(%s, %s)", (ANSWERS_CHANNEL, str(row["id"])))
            closed[row["id"]] = now["at"]
        return closed


class TaskClosed(Exception):
    """The task was revoked or expired between reading it and storing the decision."""

    def __init__(self, reason: ReasonCode) -> None:
        super().__init__(reason)
        self.reason = reason


class TooManyCalls(Exception):
    """The task has reached the largest number of calls, or of calls that wait for a person."""


class _Session:
    """One connection, used by one operation at a time and replaced after any failure."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._conn: Connection | None = None
        self._turn = asyncio.Lock()
        self._given_up: set[asyncio.Task[Any]] = set()
        self.errors = 0

    async def run[T](self, operation: Callable[[Connection], Awaitable[T]]) -> T:
        """Run an operation. It has ended after `STORE_TIMEOUT_SECONDS`, waiting included."""
        deadline = asyncio.get_running_loop().time() + STORE_TIMEOUT_SECONDS
        try:
            async with asyncio.timeout_at(deadline):
                await self._turn.acquire()
            try:
                return await self._finish(asyncio.create_task(self._work(operation)), deadline)
            finally:
                self._turn.release()
        except (psycopg.Error, OSError, TimeoutError) as error:
            self.errors += 1
            raise StoreUnavailable(str(error) or type(error).__name__) from error

    async def _finish[T](self, work: asyncio.Task[T], deadline: float) -> T:
        """Wait for an operation, but not for its end after it was given up.

        If the server does not answer at all, psycopg takes ten seconds to cancel an operation.
        """
        try:
            await asyncio.wait({work}, timeout=deadline - asyncio.get_running_loop().time())
        finally:
            if not work.done():
                self._given_up.add(work)
                work.add_done_callback(self._forget)
                work.cancel()
        if work in self._given_up:
            raise TimeoutError
        return work.result()

    def _forget(self, work: asyncio.Task[Any]) -> None:
        self._given_up.discard(work)
        if not work.cancelled():
            work.exception()  # already reported as a timeout

    async def _work[T](self, operation: Callable[[Connection], Awaitable[T]]) -> T:
        conn, self._conn = self._conn, None
        healthy = False
        try:
            if conn is None:
                conn = await connect(self._dsn)
            result = await operation(conn)
            healthy = True
            return result
        except (TaskClosed, TooManyCalls):
            healthy = True
            raise
        finally:
            # A cancelled or failed operation leaves the connection in an unknown state.
            if healthy and asyncio.current_task() not in self._given_up:
                self._conn = conn
            elif conn is not None:
                await conn.close()

    async def locked[T](self, operation: Callable[[Connection], Awaitable[T]]) -> T:
        """Run one transaction that may write to the log."""

        async def run(conn: Connection) -> T:
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOG_LOCK,))
                return await operation(conn)

        return await self.run(run)

    async def close(self) -> None:
        async with self._turn:
            conn, self._conn = self._conn, None
            if conn is not None:
                await conn.close()
        if self._given_up:
            await asyncio.wait(self._given_up, timeout=STORE_TIMEOUT_SECONDS)


def _held_row(row: DictRow) -> HeldRow:
    return HeldRow(
        row["id"],
        row["task_id"],
        row["request"],
        row["policy"],
        row["tool"],
        json.loads(row["args_json"]),
        tuple(json.loads(row["masked_json"])),
        tuple(json.loads(row["origins_json"])),
        ReasonCode(row["reason"]),
        row["deadline"],
    )


def _one(row: DictRow | None) -> DictRow:
    if row is None:
        raise StoreUnavailable("a row that must exist is missing")
    return row
