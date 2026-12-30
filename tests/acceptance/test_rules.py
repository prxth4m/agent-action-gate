"""AC-4: a tool that was not granted, an expired task and a revoked task."""

import asyncio
import time

import httpx2
import pytest
from fastmcp.exceptions import ToolError

from tests.unit.servers import HOST_KEY, ToolServer, agent, gate_for, new_task

pytestmark = pytest.mark.anyio
TOOLS = {"read_inbox": "auto"}


async def test_ac4_a_tool_that_was_not_granted(database: str) -> None:
    tools = ToolServer()
    async with gate_for(tools, database) as gate:
        _, token = await new_task(gate, TOOLS)
        async with agent(gate, token) as client:
            with pytest.raises(ToolError, match="^tool_not_granted: "):
                await client.call_tool("pay", {"to": "x", "amount": 1})
    assert tools.calls == []


async def test_ac4_an_expired_task(database: str) -> None:
    tools = ToolServer()
    async with gate_for(tools, database) as gate:
        _, token = await new_task(gate, TOOLS, ttl_seconds=1)
        async with agent(gate, token) as client:
            await client.call_tool("read_inbox")
            await asyncio.sleep(1)
            with pytest.raises(ToolError, match="^task_expired: "):
                await client.call_tool("read_inbox")
    assert len(tools.calls) == 1


async def test_ac4_a_revoked_task_ends_within_a_second_also_in_another_gate(
    database: str,
) -> None:
    tools = ToolServer()
    async with (
        gate_for(tools, database) as gate,
        gate_for(tools, database) as other_gate,
        httpx2.AsyncClient(headers={"Authorization": f"Bearer {HOST_KEY}"}) as http,
    ):
        task_id, token = await new_task(gate, TOOLS)
        async with agent(other_gate, token) as client:
            await client.call_tool("read_inbox")
            start = time.monotonic()
            assert (await http.delete(f"{gate}/v1/tasks/{task_id}")).status_code == 204
            with pytest.raises(ToolError, match="^task_revoked: "):
                await client.call_tool("read_inbox")
            assert time.monotonic() - start < 1
    assert len(tools.calls) == 1
