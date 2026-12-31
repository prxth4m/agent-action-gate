"""The waiting side of a held call, in the gate that received it."""

import asyncio
import logging
from uuid import UUID

import psycopg

from gate.contracts import ReasonCode
from gate.store.store import Store, StoreUnavailable

POLL_SECONDS = 1.0
logger = logging.getLogger("gate.approvals")


class Waiting:
    """Wakes held calls when their answer arrives, also if it was given through another gate."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._wake: dict[UUID, asyncio.Event] = {}

    @property
    def count(self) -> int:
        return len(self._wake)

    async def listen(self) -> None:
        """Run forever. If the connection is lost, waiting calls still look once per second."""
        while True:
            try:
                async with self._store.answers() as conn:
                    async for note in conn.notifies():
                        event = self._wake.get(UUID(note.payload))
                        if event is not None:
                            event.set()
            except (psycopg.Error, OSError, TimeoutError) as error:
                logger.warning("not listening for answers: %s", type(error).__name__)
            await asyncio.sleep(POLL_SECONDS)

    async def wait(self, call_id: UUID, hold_seconds: float) -> ReasonCode:
        """The final answer to a held call. The database decides when the time is up.

        If the database stays unreachable until then, the answer is `store_unavailable`.
        """
        event = self._wake[call_id] = asyncio.Event()
        give_up = asyncio.get_running_loop().time() + hold_seconds + 2 * POLL_SECONDS
        try:
            while True:
                try:
                    answer = await self._store.current_answer(call_id)
                    if answer is not None:
                        return answer.reason
                except StoreUnavailable:
                    if asyncio.get_running_loop().time() > give_up:
                        return ReasonCode.STORE_UNAVAILABLE
                try:
                    async with asyncio.timeout(POLL_SECONDS):
                        await event.wait()
                        event.clear()
                except TimeoutError:
                    pass
        finally:
            del self._wake[call_id]
