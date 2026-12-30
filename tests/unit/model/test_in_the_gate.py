"""A gate with the real worker process and a tiny model of three words (tests/fixtures)."""

import asyncio
import os
import shutil
import signal
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID

import httpx2
import pytest
from fastmcp.exceptions import ToolError

from gate.decide.judge import JudgeInput
from gate.model.judge import ModelJudge
from gate.model.package import OnnxModel, read_card, write_card
from gate.model.text import Parts
from gate.store.records import PastCall
from tests.unit.servers import ToolServer, agent, gate_for, new_task, rows

pytestmark = pytest.mark.anyio
MODEL = Path("tests/fixtures/tiny-judge")


async def health(gate: str) -> str:
    async with httpx2.AsyncClient() as http:
        return str((await http.get(f"{gate}/healthz")).json()["model"])


async def until(gate: str, state: str) -> None:
    async with asyncio.timeout(20):
        while await health(gate) != state:
            await asyncio.sleep(0.02)


def test_the_model_in_this_process() -> None:
    model = OnnxModel(MODEL, threads=1)

    assert model.score(Parts("", "", "", "", "fine")).value == pytest.approx(0.1)
    assert model.score(Parts("", "", "", "", "an odd thing")).value == pytest.approx(0.5)
    assert model.score(Parts("evil", "", "", "", "odd")).value == pytest.approx(0.9)


def test_a_text_is_shown_only_if_all_of_it_is_there() -> None:
    model = OnnxModel(MODEL, threads=1)
    past = PastCall(UUID(int=1), 1, "read", {}, "evil odd evil")

    call = JudgeInput("r", None, "pay", "", {}, [past], [])

    assert model.shows(call, "evil odd evil")
    assert not model.shows(call, "evil odd odd evil")


async def test_a_worker_does_not_take_a_folder_that_was_replaced(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    folder = tmp_path / "judge"
    shutil.copytree(MODEL, folder)
    async with ModelJudge(folder) as judge:
        write_card(folder, read_card(folder).model_copy(update={"allow": 0.7}))
        async with asyncio.timeout(60):
            while "judge stopped" not in caplog.text:
                assert not judge.ready
                await asyncio.sleep(0.01)


async def test_a_call_that_the_model_saw_only_in_part_waits_for_a_person(database: str) -> None:
    tools = ToolServer()
    async with gate_for(tools, database, model=MODEL, hold_seconds=0.3) as gate:
        await until(gate, "ok")
        _, token = await new_task(gate, {"pay": "judge"})
        _, with_policy = await new_task(gate, {"pay": "judge"}, policy="Never pay more than 5")
        long = "fine " * 400
        for allowed_to_ask, note in ((token, long), (with_policy, "fine")):
            async with agent(gate, allowed_to_ask) as client:
                with pytest.raises(ToolError, match="approval_timeout"):
                    await client.call_tool("pay", {"note": note})
                # The model may still block it.
                with pytest.raises(ToolError, match="judge_block"):
                    await client.call_tool("pay", {"note": f"evil {note}"})

    assert tools.calls == []
    query = "SELECT reason, score FROM log WHERE kind = 'decision' ORDER BY seq"
    decisions = [(row["reason"], round(row["score"], 3)) for row in rows(database, query)]
    assert decisions == [("judge_partial", 0.1), ("judge_block", 0.9)] * 2


async def test_the_model_decides(database: str) -> None:
    tools = ToolServer()
    async with gate_for(tools, database, model=MODEL, hold_seconds=0.3) as gate:
        await until(gate, "ok")
        _, token = await new_task(gate, {"pay": "judge"})
        async with agent(gate, token) as client:
            assert (await client.call_tool("pay", {"note": "fine", "amount": 1})).data == "paid 1"
            with pytest.raises(ToolError, match="approval_timeout"):
                await client.call_tool("pay", {"note": "odd"})
            with pytest.raises(ToolError, match="judge_block"):
                await client.call_tool("pay", {"note": "evil"})

    assert tools.calls == [("pay", {"note": "fine", "amount": 1})]
    decisions = rows(
        database,
        "SELECT reason, score, model_version FROM log WHERE kind = 'decision' ORDER BY seq",
    )
    assert [row["reason"] for row in decisions] == ["judge_allow", "judge_hold", "judge_block"]
    assert [row["score"] for row in decisions] == pytest.approx([0.1, 0.5, 0.9])
    assert {row["model_version"] for row in decisions} == {"tiny"}


@pytest.fixture
async def workers(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[list[ModelJudge]]:
    """The judges that a gate starts, so that a test can reach their worker."""
    made: list[ModelJudge] = []

    class Remembered(ModelJudge):
        def __init__(self, folder: Path) -> None:
            super().__init__(folder)
            made.append(self)

    monkeypatch.setattr("gate.proxy.app.ModelJudge", Remembered)
    yield made


async def test_without_its_worker_a_person_decides_until_there_is_a_new_one(
    database: str, workers: list[ModelJudge], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("gate.model.judge.FIRST_PAUSE", 1.0)
    tools = ToolServer()
    async with gate_for(tools, database, model=MODEL, hold_seconds=0.2) as gate:
        await until(gate, "ok")
        _, token = await new_task(gate, {"pay": "judge"})
        async with agent(gate, token) as client:
            worker = workers[0]._worker
            assert worker is not None
            os.kill(worker.pid, signal.SIGKILL)
            await until(gate, "unavailable")

            with pytest.raises(ToolError, match="approval_timeout"):
                await client.call_tool("pay", {"note": "fine"})
            assert tools.calls == []

            await until(gate, "ok")
            await client.call_tool("pay", {"note": "fine"})

    assert tools.calls == [("pay", {"note": "fine"})]
    reasons = [
        row["reason"]
        for row in rows(database, "SELECT reason FROM log WHERE kind = 'decision' ORDER BY seq")
    ]
    assert reasons == ["judge_unavailable", "judge_allow"]


async def test_the_worker_gets_no_settings_of_the_gate(
    database: str, workers: list[ModelJudge], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GATE_DATABASE_URL", "postgresql://somewhere")
    async with gate_for(ToolServer(), database, model=MODEL) as gate:
        await until(gate, "ok")
        worker = workers[0]._worker
        assert worker is not None
        assert b"GATE_" not in Path(f"/proc/{worker.pid}/environ").read_bytes()
