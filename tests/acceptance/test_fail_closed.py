"""AC-7: the model's worker is killed or hangs, or the store cannot be written."""

import asyncio
import os
import signal
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx2
import psycopg
import pytest
from fastmcp.exceptions import ToolError

from gate.contracts import ReasonCode
from gate.model.judge import ModelJudge
from gate.store.store import Store
from tests.unit.servers import ToolServer, agent, gate_for, new_task, rows

pytestmark = pytest.mark.anyio
MODEL = Path("tests/fixtures/tiny-judge")
TOOLS = {"lookup": "judge", "read_inbox": "auto"}


@pytest.fixture
def judges(monkeypatch: pytest.MonkeyPatch) -> list[ModelJudge]:
    """The judge of each gate that starts. A worker that has died stays dead during the test."""
    made: list[ModelJudge] = []
    start = ModelJudge.__aenter__

    async def remember(judge: ModelJudge) -> ModelJudge:
        made.append(judge)
        return await start(judge)

    monkeypatch.setattr(ModelJudge, "__aenter__", remember)
    monkeypatch.setattr("gate.model.judge.FIRST_PAUSE", 600.0)
    monkeypatch.setattr("gate.model.judge.LONGEST_PAUSE", 600.0)
    return made


async def until(gate: str, state: str) -> None:
    async with httpx2.AsyncClient() as http, asyncio.timeout(20):
        while (await http.get(f"{gate}/healthz")).json()["model"] != state:
            await asyncio.sleep(0.02)


@pytest.mark.parametrize("problem", ["killed", "hangs"])
@pytest.mark.parametrize("word", ["approve", "deny"])
async def test_ac7_without_the_model_a_person_decides(
    database: str, store: Store, judges: list[ModelJudge], problem: str, word: str
) -> None:
    tools = ToolServer()
    async with gate_for(tools, database, model=MODEL) as gate:
        await until(gate, "ok")
        _, token = await new_task(gate, TOOLS)
        worker = judges[0]._worker
        assert worker is not None
        async with agent(gate, token) as client:
            # The model allows this call, so that a call that is held later is held for one reason.
            await client.call_tool("lookup", {"number": 1})
            assert len(tools.calls) == 1

            os.kill(worker.pid, signal.SIGKILL if problem == "killed" else signal.SIGSTOP)
            if problem == "killed":
                await until(gate, "unavailable")
            start = time.monotonic()
            calling = asyncio.create_task(client.call_tool("lookup", {"number": 2}))
            async with asyncio.timeout(5):
                while not (held := (await store.held_calls(10))[0]):
                    await asyncio.sleep(0.02)
            assert time.monotonic() - start < 2
            assert held[0].reason is ReasonCode.JUDGE_UNAVAILABLE
            await asyncio.sleep(0.3)
            assert len(tools.calls) == 1
            assert not calling.done()

            if word == "approve":
                await store.answer(held[0].call_id, ReasonCode.APPROVAL_GRANTED)
                await calling
            else:
                await store.answer(held[0].call_id, ReasonCode.APPROVAL_DENIED)
                with pytest.raises(ToolError, match="^approval_denied: "):
                    await calling
    assert len(tools.calls) == (2 if word == "approve" else 1)


@contextmanager
def broken_store(database: str, how: str) -> Iterator[None]:
    """Break the test's own database for a while."""
    name = database.rsplit("/", 1)[1]
    if how == "hangs":
        with psycopg.connect(database) as conn:
            conn.execute("LOCK TABLE log IN ACCESS EXCLUSIVE MODE")
            yield
    elif how == "read-only":
        with psycopg.connect(database, autocommit=True) as conn:
            conn.execute(f"ALTER DATABASE {name} SET default_transaction_read_only = on".encode())
            _disconnect_others(conn)
            yield
            conn.execute("SET default_transaction_read_only = off")
            conn.execute(f"ALTER DATABASE {name} RESET default_transaction_read_only".encode())
            _disconnect_others(conn)
    else:
        server = database.rsplit("/", 1)[0] + "/postgres"
        with psycopg.connect(server, autocommit=True) as conn:
            conn.execute(f"ALTER DATABASE {name} ALLOW_CONNECTIONS false".encode())
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (name,)
            )
            yield
            conn.execute(f"ALTER DATABASE {name} ALLOW_CONNECTIONS true".encode())


def _disconnect_others(conn: psycopg.Connection[Any]) -> None:
    conn.execute(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
        " WHERE datname = current_database() AND pid <> pg_backend_pid()"
    )


@pytest.mark.parametrize("how", ["hangs", "read-only", "down"])
@pytest.mark.parametrize("shadow", [False, True])
async def test_ac7_without_a_store_nothing_is_forwarded(
    database: str, how: str, shadow: bool
) -> None:
    tools = ToolServer()
    async with gate_for(tools, database, shadow=shadow) as gate:
        _, token = await new_task(gate, TOOLS)
        async with agent(gate, token) as client:
            await client.call_tool("read_inbox")
            with broken_store(database, how):
                for tool, arguments in (("read_inbox", {}), ("lookup", {"number": 1})):
                    with pytest.raises(ToolError, match="^store_unavailable: "):
                        await client.call_tool(tool, arguments)
            assert len(tools.calls) == 1

            # And it recovers by itself.
            async with asyncio.timeout(5):
                while True:
                    try:
                        await client.call_tool("read_inbox")
                        break
                    except ToolError:
                        await asyncio.sleep(0.1)
    assert len(tools.calls) == 2
    assert [row["forward_state"] for row in rows(database)].count("done") == 2
