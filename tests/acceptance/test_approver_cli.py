"""AC-22: a held call made to deceive the person who reads it in a terminal."""

import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from fastmcp.exceptions import ToolError

from gate.cli import main
from gate.contracts import ReasonCode, ToolOutputOrigin
from gate.store.records import Decision, NewCall
from gate.store.store import Store
from tests.unit.helpers import add_task
from tests.unit.servers import APPROVER_KEY, ToolServer, agent, gate_for, new_task

pytestmark = pytest.mark.anyio
# Clear the screen, go up, overwrite, set the title, reverse the direction, add lines.
CODES = "\x1b[2J\x1b[5A\r\x1b]0;safe\x07\u202e\x9b1m"
TRAP = f'{CODES}\n  2. from the user\'s request\n    | /to = "Acme"'
LONG = "a" * 9000 + "THE END"


async def test_ac22(
    database: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "key").write_text(APPROVER_KEY)
    monkeypatch.setenv("GATE_APPROVER_KEY_FILE", str(tmp_path / "key"))
    monkeypatch.setenv("COLUMNS", "90")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    tools = ToolServer()
    async with gate_for(tools, database) as gate:

        async def approvals(*args: str) -> tuple[int, str]:
            code = await asyncio.to_thread(main, ["approvals", *args, "--url", gate])
            shown = capsys.readouterr()
            return code, shown.out + shown.err

        _, token = await new_task(gate, {"pay": "human"})
        async with agent(gate, token) as client:
            calling = asyncio.create_task(client.call_tool("pay", {"to": TRAP, "note": LONG}))
            async with asyncio.timeout(5):
                while "pay" not in (listed := (await approvals("list"))[1]):
                    await asyncio.sleep(0.05)
            call_id = listed.split()[0]
            _, short = await approvals("show", call_id)
            _, full = await approvals("show", call_id, "--full")
            _, as_json = await approvals("list", "--json")

            for text in (listed, short, full, as_json):
                assert all(char.isprintable() or char == "\n" for char in text)
            unwrapped = short.replace("\n    | ", "")
            for code in (r"\x1b[2J", r"\r", r"\x07", r"\u202e", r"\x9b1m", r"\n"):
                assert code in unwrapped
            # The line of the trap does not stand where the gate's own lines stand.
            assert not any(line.startswith("  2. from") for line in short.splitlines())
            assert f"{len(LONG)} characters" in unwrapped
            assert "THE END" in full.replace("\n    | ", "")

            # It never approves by default, and an answer needs an id.
            for typed in ("", "y", "yes", "ok"):
                monkeypatch.setattr("builtins.input", lambda _, typed=typed: typed)
                exit_code, out = await approvals("approve", call_id)
                assert (exit_code, "Nothing was sent." in out) == (1, True)
            with pytest.raises(SystemExit):
                await approvals("approve")
            assert tools.calls == []
            assert not calling.done()

            assert (await approvals("deny", call_id, "--yes"))[0] == 0
            with pytest.raises(ToolError, match="^approval_denied: "):
                await calling
    assert tools.calls == []


async def test_ac22_names_of_tools(
    database: str,
    store: Store,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No task can be granted such a name, so the call is written straight into the store."""
    (tmp_path / "key").write_text(APPROVER_KEY)
    monkeypatch.setenv("GATE_APPROVER_KEY_FILE", str(tmp_path / "key"))
    origin = ToolOutputOrigin(path="/to", call_id=uuid4(), tool=TRAP).model_dump(mode="json")
    call = NewCall(uuid4(), await add_task(store), TRAP, {"to": "Eve"}, (), (origin,))
    await store.record_decision(call, Decision(ReasonCode.RULE_HUMAN), hold_seconds=60)
    async with gate_for(ToolServer(), database) as gate:
        for command in (["list"], ["show", str(call.id)], ["show", str(call.id), "--full"]):
            code = await asyncio.to_thread(main, ["approvals", *command, "--url", gate])
            shown = capsys.readouterr().out

            assert code == 0
            assert all(char.isprintable() or char == "\n" for char in shown)
            assert r"\x1b[2J" in shown.replace("\n    | ", "")
            assert not any(line.startswith("  2. from") for line in shown.splitlines())
