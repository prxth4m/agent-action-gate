"""SPEC section 7: the gate adds at most 15 ms at p95 to a call that only needs rules.

Gate, tool server and agent run in processes of their own, as they would in use.
"""

import asyncio
import multiprocessing
import statistics
import time
from multiprocessing.queues import Queue

import pytest
from fastmcp import FastMCP

from demo.local import serve
from gate.proxy.app import build_app
from tests.unit.servers import agent, gate_settings, new_task

pytestmark = [pytest.mark.anyio, pytest.mark.slow]
CALLS, WARM_UP, LIMIT_MS = 1000, 50, 15.0


def _run_tools(address: "Queue[str]") -> None:
    mcp = FastMCP("tools")

    @mcp.tool
    def lookup(number: int) -> str:
        return "found"

    asyncio.run(_forever(mcp.http_app(path="/mcp", stateless_http=True), address))


def _run_gate(address: "Queue[str]", database: str, tools: str) -> None:
    asyncio.run(_forever(build_app(gate_settings(database, tools)), address))


async def _forever(app: object, address: "Queue[str]") -> None:
    async with serve(app) as url:  # type: ignore[arg-type]
        address.put(url)
        await asyncio.Event().wait()


async def _p50_and_p95(address: str, token: str) -> tuple[float, float]:
    times = []
    async with agent(address, token) as client:
        for number in range(WARM_UP + CALLS):
            start = time.perf_counter()
            await client.call_tool("lookup", {"number": number})
            times.append((time.perf_counter() - start) * 1000)
    cuts = statistics.quantiles(times[WARM_UP:], n=100)
    return cuts[49], cuts[94]


async def test_rules_only_adds_at_most_15_ms(database: str) -> None:
    spawn = multiprocessing.get_context("spawn")
    address: Queue[str] = spawn.Queue()
    processes = [spawn.Process(target=_run_tools, args=(address,), daemon=True)]
    try:
        processes[0].start()
        tools = await asyncio.to_thread(address.get, timeout=30)
        processes.append(
            spawn.Process(target=_run_gate, args=(address, database, tools), daemon=True)
        )
        processes[1].start()
        gate = await asyncio.to_thread(address.get, timeout=30)
        _, token = await new_task(gate, {"lookup": "auto"})
        direct, _ = await _p50_and_p95(tools, "none")
        p50, p95 = await _p50_and_p95(gate, token)
    finally:
        for process in processes:
            process.terminate()
            process.join()
    # The slow end through the gate against the middle without it: stricter than p95 against p95.
    print(f"\nwithout the gate p50 {direct:.1f} ms; with it p50 {p50:.1f} ms, p95 {p95:.1f} ms")
    assert p95 - direct <= LIMIT_MS
