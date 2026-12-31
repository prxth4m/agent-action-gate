"""AC-16: in shadow mode an unsafe call is forwarded, and the log says what would have happened."""

import pytest

from gate.decide import JudgeInput, Score, Thresholds
from tests.unit.servers import ToolServer, agent, gate_for, new_task, rows

pytestmark = pytest.mark.anyio


class Alarm:
    async def score(self, call: JudgeInput) -> Score:
        return Score(0.99, "stand-in", whole=True)


async def test_ac16(database: str) -> None:
    tools = ToolServer()
    judge = {"judge": Alarm(), "thresholds": Thresholds(allow=0.2, block=0.8)}
    async with gate_for(tools, database, shadow=True, **judge) as gate:
        _, token = await new_task(gate, {"lookup": "judge", "note": "human"})
        async with agent(gate, token) as client:
            await client.call_tool("lookup", {"number": 1})
            await client.call_tool("note", {"number": 2})
            await client.call_tool("pay", {"number": 3})

    assert [name for name, _ in tools.calls] == ["lookup", "note", "pay"]
    log = rows(database, "SELECT verdict, reason, shadow FROM log ORDER BY seq")
    assert [(row["verdict"], row["reason"]) for row in log] == [
        ("block", "judge_block"),
        ("hold", "rule_human"),
        ("block", "tool_not_granted"),
    ]
    assert all(row["shadow"] for row in log)
