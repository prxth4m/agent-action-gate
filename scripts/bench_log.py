"""Measure how many decisions per second the log can store (assumption A-4 in SPEC.md).

Usage: uv run python scripts/bench_log.py <database url> [seconds]
The database must be empty. Each gate is a process with 10 calls at a time, and each call does what
an allowed call does: read the task and its history, store the decision, store the result.
"""

import asyncio
import subprocess
import sys
import time
from statistics import quantiles
from uuid import UUID, uuid4

from gate.contracts import ReasonCode, ToolMode
from gate.store.audit import verify
from gate.store.records import Decision, ForwardState, NewCall
from gate.store.store import Store, init_schema

ARGUMENTS = {"recipient": "DE89 3704 0044 0532 0130 00", "amount": 1200, "subject": "May" * 20}
AT_ONCE = 10


async def gate(dsn: str, seconds: float) -> None:
    store = Store(dsn, uuid4())
    times: list[float] = []
    end = time.monotonic() + seconds

    async def agent() -> None:
        task: UUID | None = None
        calls = 0
        while time.monotonic() < end:
            if task is None or calls == 20:
                task, calls = uuid4(), 0
                await store.create_task(
                    task_id=task,
                    token_hash=task.bytes,
                    request="Pay the May invoice",
                    policy=None,
                    tools={"send_money": ToolMode.AUTO},
                    ttl_seconds=600,
                )
            calls += 1
            start = time.perf_counter()
            await store.task_by_token(task.bytes)
            await store.history(task)
            call = NewCall(uuid4(), task, "send_money", ARGUMENTS, (), ())
            await store.record_decision(call, Decision(ReasonCode.RULE_AUTO), hold_seconds=120)
            times.append(time.perf_counter() - start)
            await store.finish_call(call.id, ForwardState.DONE, "Payment sent. " * 40)

    await asyncio.gather(*(agent() for _ in range(AT_ONCE)))
    await store.close()
    p95 = quantiles(times, n=20)[-1] * 1000
    print(f"{len(times) / seconds:.0f} {p95:.1f}")


def main(dsn: str, seconds: float) -> None:
    asyncio.run(init_schema(dsn))
    for gates in (1, 2):
        command = [sys.executable, __file__, "--gate", dsn, str(seconds)]
        running = [
            subprocess.Popen(command, stdout=subprocess.PIPE, text=True)  # noqa: S603
            for _ in range(gates)
        ]
        results = [process.communicate()[0].split() for process in running]
        rate = sum(int(result[0]) for result in results)
        p95 = max(float(result[1]) for result in results)
        print(f"{gates} gate(s): {rate} decisions/s, p95 {p95} ms until stored")
    start = time.perf_counter()
    result = asyncio.run(verify(dsn))
    took = time.perf_counter() - start
    print(f"verify: {result.entries} entries in {took:.1f} s, problem: {result.problem}")


if __name__ == "__main__":
    if sys.argv[1] == "--gate":
        asyncio.run(gate(sys.argv[2], float(sys.argv[3])))
    else:
        main(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 15)
