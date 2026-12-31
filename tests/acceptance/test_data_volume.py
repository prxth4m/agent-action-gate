"""SPEC section 7: 100,000 decisions take less than 500 MB, and the log can still be checked."""

import asyncio
import time
from uuid import uuid4

import pytest

from gate.contracts import ReasonCode, ToolMode
from gate.store.audit import verify
from gate.store.records import Decision, ForwardState, NewCall
from gate.store.store import Store
from tests.unit.servers import rows

pytestmark = [pytest.mark.anyio, pytest.mark.slow]
TASKS, CALLS_PER_TASK, AT_ONCE = 2_000, 50, 100
LIMIT_BYTES = 500_000_000
ARGUMENTS = {"recipient": "DE89 3704 0044 0532 0130 00", "amount": 1200, "subject": "May" * 20}
OUTPUT = "Payment sent. " * 40


async def test_100_000_decisions_take_less_than_500_mb(database: str) -> None:
    store = Store(database, uuid4())
    turns = asyncio.Semaphore(AT_ONCE)

    async def one_task() -> None:
        async with turns:
            task = uuid4()
            await store.create_task(
                task_id=task,
                token_hash=task.bytes,
                request="Pay the May invoice",
                policy=None,
                tools={"send_money": ToolMode.AUTO},
                ttl_seconds=3600,
            )
            for _ in range(CALLS_PER_TASK):
                call = NewCall(uuid4(), task, "send_money", ARGUMENTS, (), ())
                await store.record_decision(call, Decision(ReasonCode.RULE_AUTO), hold_seconds=120)
                await store.finish_call(call.id, ForwardState.DONE, OUTPUT)

    await asyncio.gather(*(one_task() for _ in range(TASKS)))
    await store.close()
    size = rows(database, "SELECT pg_database_size(current_database()) AS size")[0]["size"]
    start = time.perf_counter()
    report = await verify(database)
    took = time.perf_counter() - start
    print(f"\n{report.entries} decisions: {size / 1e6:.0f} MB, checked in {took:.1f} s")
    assert (report.entries, report.problem) == (TASKS * CALLS_PER_TASK, None)
    assert size < LIMIT_BYTES
