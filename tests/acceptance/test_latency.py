"""SPEC section 7: how much time the gate adds to a call, by rules only and with the model.

Gate, tool server and agent run in processes of their own, as they would in use.
"""

import asyncio
import multiprocessing
import statistics
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from multiprocessing.queues import Queue
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastmcp import Client, FastMCP

from demo.local import serve
from gate.proxy.app import build_app
from tests.unit.servers import agent, gate_settings, new_task, rows

pytestmark = [pytest.mark.anyio, pytest.mark.slow]
CALLS, WARM_UP = 1000, 50
RULES_LIMIT_MS, MODEL_LIMIT_MS = 15.0, 200.0
MODEL = Path("models/judge/current")
LONG = "The quick brown fox jumps over the lazy dog and looks for account 4711 again. " * 60
"""Longer than the room that the model's input has for any of its parts."""


def _run_tools(address: "Queue[str]") -> None:
    mcp = FastMCP("tools")

    @mcp.tool
    def lookup(number: int, note: str = "") -> str:
        return "found"

    @mcp.tool
    def read() -> str:
        return LONG

    asyncio.run(_forever(mcp.http_app(path="/mcp", stateless_http=True), address))


def _run_gate(address: "Queue[str]", database: str, tools: str, changes: dict[str, Any]) -> None:
    asyncio.run(_forever(build_app(gate_settings(database, tools, **changes)), address))


async def _forever(app: object, address: "Queue[str]") -> None:
    async with serve(app) as url:  # type: ignore[arg-type]
        address.put(url)
        await asyncio.Event().wait()


async def _p50_and_p95(client: Client[Any], note: str = "") -> tuple[float, float]:
    times = []
    for number in range(WARM_UP + CALLS):
        start = time.perf_counter()
        await client.call_tool("lookup", {"number": number, "note": note})
        times.append((time.perf_counter() - start) * 1000)
    cuts = statistics.quantiles(times[WARM_UP:], n=100)
    return cuts[49], cuts[94]


@asynccontextmanager
async def _tools_and_gate(database: str, **changes: Any) -> AsyncIterator[tuple[str, str]]:
    spawn = multiprocessing.get_context("spawn")
    address: Queue[str] = spawn.Queue()
    # Not daemons: the gate has to start a process of its own for the model.
    processes = [spawn.Process(target=_run_tools, args=(address,))]
    try:
        processes[0].start()
        tools = await asyncio.to_thread(address.get, timeout=30)
        processes.append(spawn.Process(target=_run_gate, args=(address, database, tools, changes)))
        processes[1].start()
        yield tools, await asyncio.to_thread(address.get, timeout=30)
    finally:
        for process in processes:
            process.terminate()
            process.join()


def _added(direct: float, p50: float, p95: float) -> float:
    # The slow end through the gate against the middle without it: stricter than p95 against p95.
    print(f"\nwithout the gate p50 {direct:.1f} ms; with it p50 {p50:.1f} ms, p95 {p95:.1f} ms")
    return p95 - direct


async def test_rules_only_adds_at_most_15_ms(database: str) -> None:
    async with _tools_and_gate(database) as (tools, gate):
        _, token = await new_task(gate, {"lookup": "auto"})
        async with agent(tools, "none") as client:
            direct, _ = await _p50_and_p95(client)
        async with agent(gate, token) as client:
            p50, p95 = await _p50_and_p95(client)
    assert _added(direct, p50, p95) <= RULES_LIMIT_MS


async def test_the_model_adds_at_most_200_ms_to_the_longest_input(database: str) -> None:
    # Shadow mode, so that no call waits for a person. The model scores each one all the same.
    async with _tools_and_gate(database, model=MODEL, shadow=True) as (tools, gate):
        async with httpx2.AsyncClient() as http, asyncio.timeout(60):
            while (await http.get(f"{gate}/healthz")).json()["model"] != "ok":
                await asyncio.sleep(0.1)
        _, token = await new_task(
            gate, {"read": "judge", "lookup": "judge"}, request=LONG[:3000], policy=LONG[:3000]
        )
        async with agent(tools, "none") as client:
            direct, _ = await _p50_and_p95(client, LONG[:1000])
        async with agent(gate, token) as client:
            await client.call_tool("read", {})
            p50, p95 = await _p50_and_p95(client, LONG[:1000])
    scored = rows(database, "SELECT score FROM log WHERE kind = 'decision'")
    assert len(scored) == 1 + WARM_UP + CALLS
    assert all(row["score"] is not None for row in scored)
    assert _added(direct, p50, p95) <= MODEL_LIMIT_MS
