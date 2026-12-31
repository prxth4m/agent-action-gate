"""The tools behind the gate, in a process with processors of its own."""

import asyncio
import multiprocessing
import os
from collections.abc import Iterator
from contextlib import contextmanager
from multiprocessing.queues import Queue

from fastmcp import FastMCP

from demo.local import serve
from loadtest.load import use_processors
from loadtest.stack import host_address

TEXT = "The quick brown fox jumps over the lazy dog and looks for account 4711 again. " * 60
"""Longer than the room that the model's input has for any of its parts."""


def _tools(address: "Queue[tuple[str, int]]", host: str, processors: str) -> None:
    use_processors(processors)
    mcp = FastMCP("tools")

    @mcp.tool
    def lookup(number: int, note: str = "") -> str:
        return "found"

    @mcp.tool
    def read() -> str:
        return TEXT

    async def run() -> None:
        app = mcp.http_app(path="/mcp", stateless_http=True)
        async with serve(app, host) as url:
            address.put((url, os.getpid()))
            await asyncio.Event().wait()

    asyncio.run(run())


@contextmanager
def tool_server(processors: str) -> Iterator[tuple[str, int]]:
    """Yields its address and its process."""
    spawn = multiprocessing.get_context("spawn")
    address: Queue[tuple[str, int]] = spawn.Queue()
    process = spawn.Process(target=_tools, args=(address, host_address(), processors), daemon=True)
    process.start()
    try:
        yield address.get(timeout=30)
    finally:
        process.terminate()
        process.join()
