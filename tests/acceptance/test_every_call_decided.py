"""AC-3: 1,000 mixed calls, 5 at a time. One decision each, and only allowed calls arrive."""

import asyncio
import random
from collections import Counter

import pytest
from fastmcp.exceptions import ToolError

from gate.contracts import ReasonCode
from gate.store.audit import verify
from gate.store.store import Store
from tests.unit.servers import ToolServer, agent, gate_for, new_task, rows

pytestmark = pytest.mark.anyio
CALLS, AT_ONCE = 1000, 5
# `pay` needs a person and `note` the judge, who is absent here, so that a person decides too.
TOOLS = {"read_inbox": "auto", "lookup": "auto", "pay": "human", "note": "judge"}


async def test_ac3(database: str, store: Store) -> None:
    chooser = random.Random(3)  # noqa: S311
    wanted = [chooser.choice(["lookup", "pay", "note", "forbidden"]) for _ in range(CALLS)]
    tools = ToolServer()

    async def person() -> None:
        """Approves calls with an even number and denies the others."""
        while True:
            for call in (await store.held_calls(100))[0]:
                even = call.arguments["number"] % 2 == 0
                answer = ReasonCode.APPROVAL_GRANTED if even else ReasonCode.APPROVAL_DENIED
                await store.answer(call.call_id, answer)
            await asyncio.sleep(0.005)

    passed: set[int] = set()
    async with gate_for(tools, database) as gate:
        _, token = await new_task(gate, TOOLS)
        answering = asyncio.create_task(person())
        numbers = iter(range(CALLS))

        async def one_agent() -> None:
            async with agent(gate, token) as client:
                for number in numbers:
                    try:
                        await client.call_tool(wanted[number], {"number": number})
                        passed.add(number)
                    except ToolError:
                        pass

        await asyncio.gather(*(one_agent() for _ in range(AT_ONCE)))
        answering.cancel()

    allowed = {n for n in range(CALLS) if wanted[n] == "lookup"} | {
        n for n in range(CALLS) if wanted[n] in ("pay", "note") and n % 2 == 0
    }
    arrived = Counter(arguments["number"] for _, arguments in tools.calls)
    assert set(arrived) == allowed == passed
    assert set(arrived.values()) == {1}

    decisions = rows(
        database,
        "SELECT c.args_json::json->>'number' AS number, l.reason FROM log l"
        " JOIN calls c ON c.id = l.call_id WHERE l.kind = 'decision'",
    )
    reasons = {int(row["number"]): row["reason"] for row in decisions}
    assert len(decisions) == len(reasons) == CALLS
    expected = {
        "lookup": "rule_auto",
        "pay": "rule_human",
        "note": "judge_unavailable",
        "forbidden": "tool_not_granted",
    }
    assert reasons == {n: expected[wanted[n]] for n in range(CALLS)}
    assert (await verify(database)).problem is None
