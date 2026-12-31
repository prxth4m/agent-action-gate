"""Sends calls at a fixed rate, whether or not earlier ones were answered.

A client that waits for each answer sends less when the gate is slow, and so hides that it is slow.
For the same reason the time of a call starts when it was due, not when it was sent.
"""

import asyncio
import os
import re
import time
from collections.abc import Sequence
from typing import Any

import httpx2

from loadtest.figures import Sent

HEADERS = {
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": "2025-06-18",
}
CONNECTIONS = 180
"""Below the 200 that nginx allows for one address."""
_REASON = re.compile(r'"text":"(\w+):')


def request(number: int, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    params = {"name": tool, "arguments": arguments}
    return {"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": params}


async def send(
    address: str,
    tokens: Sequence[str],
    rate: float,
    seconds: float,
    *,
    arguments: dict[str, Any],
    timeout: float,
    first: int = 0,
) -> list[Sent]:
    """What became of each call. The tasks take turns."""
    count = round(rate * seconds)
    limits = httpx2.Limits(max_connections=CONNECTIONS, max_keepalive_connections=CONNECTIONS)
    async with httpx2.AsyncClient(headers=HEADERS, limits=limits, timeout=timeout) as http:
        start = time.perf_counter() + 0.1

        async def one(index: int) -> Sent:
            due = start + index / rate
            late = time.perf_counter() - due
            number = first + index
            try:
                async with asyncio.timeout(timeout):
                    answer = await http.post(
                        f"{address}/mcp",
                        json=request(number, "lookup", {"number": number, **arguments}),
                        headers={"Authorization": f"Bearer {tokens[number % len(tokens)]}"},
                    )
                error = _error(answer)
            except (TimeoutError, httpx2.HTTPError) as problem:
                error = type(problem).__name__
            return Sent(time.perf_counter() - due, late, error)

        async with asyncio.TaskGroup() as group:
            running = []
            for index in range(count):
                if (wait := start + index / rate - time.perf_counter()) > 0:
                    await asyncio.sleep(wait)
                running.append(group.create_task(one(index)))
    return [task.result() for task in running]


def _error(answer: httpx2.Response) -> str:
    if answer.status_code != 200:
        return f"HTTP {answer.status_code}"
    if '"isError":false' in answer.text:
        return ""
    reason = _REASON.search(answer.text)
    return reason[1] if reason else "error of the tool"


def use_processors(processors: str) -> None:
    os.sched_setaffinity(0, {int(number) for number in processors.split(",")})
