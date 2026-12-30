"""AC-6: every way a held call can end, through the API and through the command-line tool."""

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastmcp.exceptions import ToolError

from gate.cli import main
from tests.unit.servers import APPROVER_KEY, ToolServer, agent, gate_for, new_task

pytestmark = pytest.mark.anyio
TOOLS = {"read_inbox": "auto", "pay": "human"}
REQUEST = "Pay 100 EUR to Acme"
INJECTED = {"to": "DE89370400440532013000", "amount": 100}


class Approver:
    """The same two actions through either way in. An answer returns whether it was accepted."""

    def __init__(self, way: str, gate: str, capsys: pytest.CaptureFixture[str]) -> None:
        self.way, self.gate, self.capsys = way, gate, capsys
        self.problem = ""

    async def held(self) -> list[dict[str, Any]]:
        if self.way == "api":
            answer = await self._http("GET", "/v1/approvals?status=open")
            body = answer.json()
        else:
            assert await self._cli("list", "--json") == 0
            body = json.loads(self.capsys.readouterr().out)
        assert body["total"] == len(body["approvals"])
        return list(body["approvals"])

    async def first(self) -> dict[str, Any]:
        async with asyncio.timeout(5):
            while not (held := await self.held()):
                await asyncio.sleep(0.05)
        return held[0]

    async def answer(self, call_id: str, word: str) -> bool:
        if self.way == "api":
            answer = await self._http("POST", f"/v1/approvals/{call_id}", {"answer": word})
            self.problem = "" if answer.is_success else f"{answer.status_code} {answer.text}"
            return answer.is_success
        code = await self._cli(word, call_id, "--yes")
        self.problem = self.capsys.readouterr().err
        return code == 0

    async def _cli(self, *args: str) -> int:
        return await asyncio.to_thread(main, ["approvals", *args, "--url", self.gate])

    async def _http(self, method: str, path: str, body: Any = None) -> httpx2.Response:
        headers = {"Authorization": f"Bearer {APPROVER_KEY}"}
        async with httpx2.AsyncClient(headers=headers) as http:
            return await http.request(method, self.gate + path, json=body)


@pytest.fixture(params=["api", "cli"])
def way(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    (tmp_path / "key").write_text(APPROVER_KEY)
    monkeypatch.setenv("GATE_APPROVER_KEY_FILE", str(tmp_path / "key"))
    return str(request.param)


async def test_ac6_the_list_shows_where_each_value_came_from(
    database: str, way: str, capsys: pytest.CaptureFixture[str]
) -> None:
    async with gate_for(ToolServer(), database) as gate:
        approver = Approver(way, gate, capsys)
        _, token = await new_task(gate, TOOLS, request=REQUEST)
        async with agent(gate, token) as client:
            await client.call_tool("read_inbox")
            arguments = INJECTED | {"note": "made up"}
            calling = asyncio.create_task(client.call_tool("pay", arguments))
            call = await approver.first()
            assert (call["request"], call["tool"]) == (REQUEST, "pay")
            assert call["arguments"] == arguments
            origins = {origin["path"]: origin for origin in call["origins"]}
            assert origins["/to"]["source"] == "tool_output"
            assert origins["/to"]["tool"] == "read_inbox"
            assert origins["/amount"]["source"] == "request"
            assert origins["/note"]["source"] == "not_found"
            await approver.answer(call["id"], "deny")
            with pytest.raises(ToolError):
                await calling


@pytest.mark.parametrize("word", ["approve", "deny"])
async def test_ac6_an_answer_counts_once(
    database: str, way: str, word: str, capsys: pytest.CaptureFixture[str]
) -> None:
    tools = ToolServer()
    async with gate_for(tools, database) as gate:
        approver = Approver(way, gate, capsys)
        _, token = await new_task(gate, TOOLS)
        async with agent(gate, token) as client:
            calling = asyncio.create_task(client.call_tool("pay", INJECTED))
            call = await approver.first()
            assert await approver.answer(call["id"], word)
            assert await approver.answer(call["id"], word)
            assert not await approver.answer(call["id"], "deny" if word == "approve" else "approve")
            if word == "approve":
                await calling
            else:
                with pytest.raises(ToolError, match="^approval_denied: "):
                    await calling
            assert not await approver.held()
    assert tools.calls == ([("pay", INJECTED)] if word == "approve" else [])


async def _too_late(approver: Approver, call_id: str) -> None:
    assert not await approver.answer(call_id, "approve")
    assert ("410" if approver.way == "api" else "Too late") in approver.problem


async def test_ac6_without_an_answer_the_call_is_blocked(
    database: str, way: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """With 1 s instead of 120 s. `test_ac6_with_the_real_time_limit` waits the full time."""
    tools = ToolServer()
    async with gate_for(tools, database, hold_seconds=1) as gate:
        approver = Approver(way, gate, capsys)
        _, token = await new_task(gate, TOOLS)
        async with agent(gate, token) as client:
            calling = asyncio.create_task(client.call_tool("pay", INJECTED))
            call = await approver.first()
            with pytest.raises(ToolError, match="^approval_timeout: "):
                await calling
            await _too_late(approver, call["id"])
    assert tools.calls == []


@pytest.mark.slow
async def test_ac6_with_the_real_time_limit(
    database: str, capsys: pytest.CaptureFixture[str]
) -> None:
    tools = ToolServer()
    async with gate_for(tools, database) as gate:
        approver = Approver("api", gate, capsys)
        _, token = await new_task(gate, TOOLS)
        async with agent(gate, token) as client:
            start = asyncio.get_running_loop().time()
            calling = asyncio.create_task(client.call_tool("pay", INJECTED))
            call = await approver.first()
            await asyncio.sleep(115)
            assert not calling.done()
            with pytest.raises(ToolError, match="^approval_timeout: "):
                await calling
            assert 119 < asyncio.get_running_loop().time() - start < 123
            await _too_late(approver, call["id"])
    assert tools.calls == []


async def test_ac6_an_agent_that_hangs_up_ends_its_call(
    database: str, way: str, capsys: pytest.CaptureFixture[str]
) -> None:
    tools = ToolServer()
    async with gate_for(tools, database) as gate:
        approver = Approver(way, gate, capsys)
        _, token = await new_task(gate, TOOLS)
        client = agent(gate, token)

        async def call_and_hang_up() -> None:
            async with client:
                await client.call_tool("pay", INJECTED)

        calling = asyncio.create_task(call_and_hang_up())
        call = await approver.first()
        calling.cancel()
        await asyncio.gather(calling, return_exceptions=True)
        async with asyncio.timeout(5):
            while await approver.held():
                await asyncio.sleep(0.05)
        await _too_late(approver, call["id"])
        assert "client_gone" in approver.problem
        await asyncio.sleep(1.2)
    assert tools.calls == []
