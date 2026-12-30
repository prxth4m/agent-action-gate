"""The command-line tool against a real gate."""

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from demo.local import serve
from gate.cli import main
from gate.contracts import ReasonCode
from gate.proxy.app import build_app
from gate.store.store import Store
from tests.unit.helpers import add_task, decide
from tests.unit.servers import APPROVER_KEY, HOST_KEY, gate_settings

pytestmark = pytest.mark.anyio


@pytest.fixture
async def url(database: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    (tmp_path / "key").write_text(APPROVER_KEY)
    monkeypatch.setenv("GATE_APPROVER_KEY_FILE", str(tmp_path / "key"))
    monkeypatch.setenv("COLUMNS", "120")
    async with serve(build_app(gate_settings(database, "http://127.0.0.1:9"))) as address:
        monkeypatch.setenv("GATE_URL", address)
        yield address


async def gate_command(*args: object) -> int:
    return await asyncio.to_thread(main, ["approvals", *map(str, args)])


async def hold(store: Store, **arguments: Any) -> UUID:
    return await decide(store, await add_task(store), ReasonCode.RULE_HUMAN, **arguments)


async def reason_of(store: Store, call_id: UUID) -> ReasonCode | None:
    answer = await store.current_answer(call_id)
    return answer.reason if answer else None


def at_a_terminal(monkeypatch: pytest.MonkeyPatch, typed: str) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt: typed)


async def test_list_and_show(url: str, store: Store, capsys: pytest.CaptureFixture[str]) -> None:
    assert await gate_command("list") == 0
    assert capsys.readouterr().out == "No call is waiting.\n"
    call_id = await hold(store, to="A\x1b[2Jcme")
    assert await gate_command("list") == 0
    [line] = capsys.readouterr().out.splitlines()
    assert line.startswith(str(call_id))
    assert line.endswith("send_money")
    assert await gate_command("list", "--json") == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert json.loads(out)["approvals"][0]["arguments"] == {"to": "A\x1b[2Jcme"}
    assert await gate_command("show", call_id) == 0
    out = capsys.readouterr().out
    assert "Pay the May invoice" in out
    assert r'/to = "A\x1b[2Jcme"' in out
    assert await gate_command("show", uuid4()) == 1
    assert "No waiting call has this id" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("word", "reason"),
    [("approve", ReasonCode.APPROVAL_GRANTED), ("deny", ReasonCode.APPROVAL_DENIED)],
)
async def test_an_answer_needs_the_whole_word(
    url: str,
    store: Store,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    word: str,
    reason: ReasonCode,
) -> None:
    call_id = await hold(store, to="Acme")
    for typed in ("", "y", "yes", word[0]):
        at_a_terminal(monkeypatch, typed)
        assert await gate_command(word, call_id) == 1
        out = capsys.readouterr().out
        assert '/to = "Acme"' in out
        assert "Nothing was sent." in out
        assert await reason_of(store, call_id) is None
    at_a_terminal(monkeypatch, word)
    assert await gate_command(word, call_id) == 0
    assert await reason_of(store, call_id) is reason


async def test_without_a_terminal_an_answer_needs_yes(
    url: str,
    store: Store,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    call_id = await hold(store)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert await gate_command("approve", call_id) == 2
    assert await reason_of(store, call_id) is None
    assert await gate_command("approve", call_id, "--yes") == 0
    assert await reason_of(store, call_id) is ReasonCode.APPROVAL_GRANTED
    capsys.readouterr()
    assert await gate_command("deny", call_id, "--yes") == 1
    assert "already" in capsys.readouterr().err


async def test_an_answer_needs_an_id(url: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        await gate_command("approve")
    assert stopped.value.code == 2


async def test_problems_are_explained(
    url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert await gate_command("list", "--url", "http://127.0.0.1:9") == 1
    assert "No answer from the gate" in capsys.readouterr().err
    assert await gate_command("list", "--url", "file:///etc/passwd") == 1
    (tmp_path / "key").write_text(HOST_KEY)
    assert await gate_command("list") == 1
    assert "approver key" in capsys.readouterr().err
    monkeypatch.setenv("GATE_APPROVER_KEY_FILE", "/does/not/exist")
    assert await gate_command("list") == 2
    err = capsys.readouterr().err
    assert "Cannot read the approver key" in err
    assert HOST_KEY not in err


async def test_watch_shows_each_call_once(
    url: str,
    store: Store,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    rounds = 0

    def wait(_: float) -> None:
        nonlocal rounds
        rounds += 1
        if rounds == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr("time.sleep", wait)
    call_id = await hold(store, to="Acme")
    assert await gate_command("watch") == 130
    out = capsys.readouterr().out
    assert out.count(f"Held call {call_id}") == 1
    assert '/to = "Acme"' in out


async def test_the_key_is_not_sent_on_to_another_server(
    url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import RedirectResponse, Response
    from starlette.routing import Route

    seen: list[str | None] = []

    async def other(request: Request) -> Response:
        seen.append(request.headers.get("authorization"))
        return Response("{}")

    async def redirect(request: Request) -> Response:
        return RedirectResponse("/other")

    routes = [Route("/other", other), Route("/v1/approvals", redirect)]
    async with serve(Starlette(routes=routes)) as address:
        assert await gate_command("list", "--url", address) == 1
    assert seen == []
    assert "HTTP status 307" in capsys.readouterr().err
