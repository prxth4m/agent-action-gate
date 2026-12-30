"""Connections to PostgreSQL: one operation at a time for reads, groups of operations for writes."""

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.rows import DictRow, dict_row

STORE_TIMEOUT_SECONDS = 1.0
MOST_AT_ONCE = 50
"""Writes that share one transaction. Other gates have to wait for it."""
LOG_LOCK = 0x67617465  # "gate"
# The server ends a transaction whose gate has stopped responding, so it cannot keep the log lock.
_OPTIONS = (
    "-c synchronous_commit=on -c statement_timeout=1000 -c lock_timeout=1000 "
    "-c idle_in_transaction_session_timeout=1000 -c timezone=UTC "
    # A plan made while the tables were empty would stay in use while they grow.
    "-c plan_cache_mode=force_custom_plan"
)

type Connection = psycopg.AsyncConnection[DictRow]
type Operation[T] = Callable[[Connection], Awaitable[T]]


class StoreUnavailable(Exception):
    """The store did not confirm the operation. A write may or may not have happened."""


class Refused(Exception):
    """The operation found that it must not happen. The database itself is fine."""


async def connect(dsn: str, *, options: str = _OPTIONS) -> Connection:
    return await psycopg.AsyncConnection.connect(
        dsn, autocommit=True, row_factory=dict_row, options=options
    )


class Session:
    """One connection, used by one operation at a time and replaced after any failure."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._conn: Connection | None = None
        self._turn = asyncio.Lock()
        self._given_up: set[asyncio.Task[Any]] = set()
        self.errors = 0

    async def run[T](self, operation: Operation[T]) -> T:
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

    async def _work[T](self, operation: Operation[T]) -> T:
        conn, self._conn = self._conn, None
        healthy = False
        try:
            if conn is None:
                conn = await connect(self._dsn)
            result = await operation(conn)
            healthy = True
            return result
        except Refused:
            healthy = True
            raise
        finally:
            # A cancelled or failed operation leaves the connection in an unknown state.
            if healthy and asyncio.current_task() not in self._given_up:
                self._conn = conn
            elif conn is not None:
                await conn.close()

    async def close(self) -> None:
        async with self._turn:
            conn, self._conn = self._conn, None
            if conn is not None:
                await conn.close()
        if self._given_up:
            await asyncio.wait(self._given_up, timeout=STORE_TIMEOUT_SECONDS)


@dataclass(eq=False, slots=True)
class _Write:
    operation: Operation[Any]
    locked: bool
    end: asyncio.Future[Any]
    """Cancelled as soon as nobody waits for this write any more."""


class Writer:
    """Writes that wait at the same moment share one transaction, and so one wait for the disk.

    One at a time, a gate falls behind as soon as the disk is slow for a while. In groups, a slower
    disk only makes the groups larger. No caller gets an answer before the commit, exactly as if its
    write had been alone.
    """

    def __init__(self, dsn: str) -> None:
        self._session = Session(dsn)
        self._waiting: deque[_Write] = deque()
        self._working: asyncio.Task[None] | None = None
        self.errors = 0

    async def run[T](self, operation: Operation[T]) -> T:
        """Run a single statement that does not touch the log."""
        return await self._submit(operation, locked=False)

    async def locked[T](self, operation: Operation[T]) -> T:
        """Run an operation with the lock of the log, in a transaction."""
        return await self._submit(operation, locked=True)

    async def _submit[T](self, operation: Operation[T], *, locked: bool) -> T:
        """The operation has ended after `STORE_TIMEOUT_SECONDS`, waiting included.

        A write whose caller has given up before its turn is left out. One that has begun may still
        be stored.
        """
        end: asyncio.Future[T] = asyncio.get_running_loop().create_future()
        self._waiting.append(_Write(operation, locked, end))
        if self._working is None or self._working.done():
            self._working = asyncio.create_task(self._work())
        try:
            async with asyncio.timeout(STORE_TIMEOUT_SECONDS):
                return await end
        except TimeoutError as error:
            self.errors += 1
            raise StoreUnavailable(type(error).__name__) from error
        except StoreUnavailable:
            self.errors += 1
            raise

    async def _work(self) -> None:
        while self._waiting:
            group: list[_Write] = []
            while self._waiting and len(group) < MOST_AT_ONCE:
                write = self._waiting.popleft()
                if not write.end.done():
                    group.append(write)
            if group:
                await self._store(group)

    async def _store(self, group: list[_Write]) -> None:
        async def all_of_them(conn: Connection) -> list[Any]:
            if len(group) == 1 and not group[0].locked:
                return [await group[0].operation(conn)]
            # The lock comes first, also for writes that do not need it by themselves. Otherwise
            # two gates could wait for each other, one for the lock and the other for a row.
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOG_LOCK,))
                if len(group) == 1:
                    results = [await group[0].operation(conn)]
                else:
                    results = [await one_of_them(conn, write) for write in group]
            # psycopg leaves the block without an error and without a commit in this case.
            if conn.closed:
                raise psycopg.OperationalError("the connection was lost before the commit")
            return results

        async def one_of_them(conn: Connection, write: _Write) -> Any:
            if write.end.done():
                return None  # its caller has just given up
            try:
                # A savepoint, so that a write that fails takes back only itself.
                async with conn.transaction():
                    return await write.operation(conn)
            except Exception as error:
                if conn.closed:
                    raise
                return error

        try:
            results = await self._session.run(all_of_them)
        except Exception as error:  # noqa: BLE001  each caller has to get it
            results = [error] * len(group)
        for write, result in zip(group, results, strict=True):
            if write.end.done():
                continue
            if isinstance(result, psycopg.Error):
                write.end.set_exception(StoreUnavailable(str(result)))
            elif isinstance(result, StoreUnavailable):
                write.end.set_exception(StoreUnavailable(*result.args))
            elif isinstance(result, Exception):
                write.end.set_exception(result)
            else:
                write.end.set_result(result)

    async def close(self) -> None:
        if self._working is not None:
            await self._working
        await self._session.close()
