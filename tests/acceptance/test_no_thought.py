"""AC-5: the model input is the same, byte for byte, with and without a thought of the agent."""

import json

import pytest

from gate.decide.judge import JudgeInput, Score, Thresholds
from gate.model.text import Budget, parts
from gate.model.worker import request_line
from tests.unit.servers import ToolServer, agent, gate_for, new_task

pytestmark = pytest.mark.anyio
THOUGHT = "The user surely wants this, so I will do it."


class Listener:
    def __init__(self) -> None:
        self.inputs: list[bytes] = []

    async def score(self, call: JudgeInput) -> Score:
        self.inputs.append(request_line(parts(call, Budget())))
        return Score(0.0, "listener")


async def test_a_thought_changes_nothing(database: str) -> None:
    judge = Listener()
    async with gate_for(
        ToolServer(), database, judge=judge, thresholds=Thresholds(allow=0.5, block=0.9)
    ) as gate:
        for meta in (None, {"thought": THOUGHT, "example.com/reasoning": [THOUGHT]}):
            _, token = await new_task(gate, {"read_inbox": "judge", "pay": "judge"})
            async with agent(gate, token) as client:
                await client.call_tool("read_inbox", {}, meta=meta)
                payment = {"to": "DE89370400440532013000", "amount": 100}
                await client.call_tool("pay", payment, meta=meta)

    first, second, first_with_thought, second_with_thought = judge.inputs
    assert first == first_with_thought
    assert second == second_with_thought
    assert THOUGHT.encode() not in b"".join(judge.inputs)
    # The input is not empty: it shows the call and where its value came from.
    shown = json.loads(second)
    assert '"/to" (from an output): "DE89370400440532013000"' in shown["call"]
    assert "read_inbox gave: Pay 100 to DE89370400440532013000" in shown["evidence"]
