"""AC-17 and AC-18: two gates of compose.yaml behind nginx, with one database."""

import asyncio
import random
import time
from collections import Counter
from collections.abc import AsyncIterator
from pathlib import Path

import httpx2
import pytest
from fastmcp.exceptions import ToolError

from demo.local import serve
from loadtest.stack import Stack, host_address, stack
from tests.unit.servers import UPSTREAM_KEY, ToolServer, agent, new_task

pytestmark = [pytest.mark.anyio, pytest.mark.slow]
CALLS, AT_ONCE = 1000, 20
OPEN = 10
TOOLS = {"lookup": "auto", "pay": "human", "note": "judge", "slow": "auto"}
GATES = ("gate", "gate-2")


@pytest.fixture
def tools() -> ToolServer:
    return ToolServer()


@pytest.fixture
async def gates(tools: ToolServer, tmp_path: Path) -> AsyncIterator[Stack]:
    async with serve(tools.app(), host_address()) as upstream:
        making = stack(f"{upstream}/mcp", tmp_path / "keys", "balancer", upstream_key=UPSTREAM_KEY)
        # In a thread, because the tool server lives in this one.
        running = await asyncio.to_thread(making.__enter__)
        try:
            yield running
        finally:
            tools.release.set()
            await asyncio.to_thread(making.__exit__, None, None, None)


async def answer_held_calls(gates: list[str], key: str) -> None:
    """Approve even numbers and deny the others, each time through one of the gates."""
    chooser = random.Random(17)  # noqa: S311
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {key}"}) as http:
        while True:
            held = (await http.get(f"{chooser.choice(gates)}/v1/approvals?limit=100")).json()
            for call in held["approvals"]:
                answer = "approve" if call["arguments"]["number"] % 2 == 0 else "deny"
                await http.post(
                    f"{chooser.choice(gates)}/v1/approvals/{call['id']}", json={"answer": answer}
                )
            await asyncio.sleep(0.02)


async def test_ac17(gates: Stack, tools: ToolServer) -> None:
    balancer = gates.address("balancer")
    both = [gates.address(name) for name in GATES]
    chooser = random.Random(3)  # noqa: S311
    wanted = [chooser.choice(["lookup", "pay", "note", "forbidden"]) for _ in range(CALLS)]
    task, token = await new_task(balancer, TOOLS, key=gates.key("host-key"))
    answering = asyncio.create_task(answer_held_calls(both, gates.key("approver-key")))
    passed: set[int] = set()
    numbers = iter(range(CALLS))

    async def one_agent() -> None:
        async with agent(balancer, token) as client:
            for number in numbers:
                try:
                    await client.call_tool(wanted[number], {"number": number})
                    passed.add(number)
                except ToolError:
                    pass

    async def everyone() -> None:
        await asyncio.gather(*(one_agent() for _ in range(AT_ONCE)))

    # Whichever ends first: if nobody answers any more, this fails at once.
    working = asyncio.create_task(everyone())
    await asyncio.wait({working, answering}, return_when=asyncio.FIRST_COMPLETED)
    assert not answering.done(), answering.exception()
    await working
    answering.cancel()

    # The tool server saw exactly the allowed calls, each once.
    allowed = {
        n
        for n in range(CALLS)
        if wanted[n] == "lookup" or (wanted[n] in ("pay", "note") and n % 2 == 0)
    }
    arrived = Counter(arguments["number"] for _, arguments in tools.calls)
    assert set(arrived) == allowed == passed
    assert set(arrived.values()) == {1}

    # Each call has exactly one decision, and both gates did their part.
    found = gates.rows(
        "SELECT (c.args_json::json->>'number')::int AS number, d.reason, d.gate_id,"
        " a.gate_id AS answered_by FROM log d JOIN calls c ON c.id = d.call_id"
        " LEFT JOIN log a ON a.call_id = c.id AND a.kind = 'answer' WHERE d.kind = 'decision'"
    )
    reasons = {
        "lookup": "rule_auto",
        "pay": "rule_human",
        "note": "judge_unavailable",
        "forbidden": "tool_not_granted",
    }
    assert len(found) == CALLS
    assert {row["number"]: row["reason"] for row in found} == {
        n: reasons[wanted[n]] for n in range(CALLS)
    }
    assert min(Counter(row["gate_id"] for row in found).values()) > CALLS / 10
    held = [row for row in found if row["answered_by"]]
    assert len(held) == sum(tool in ("pay", "note") for tool in wanted)
    assert sum(row["answered_by"] != row["gate_id"] for row in held) > len(held) / 10
    assert "OK" in gates.compose("exec", "-T", "gate", "gate", "audit", "verify")

    # A revoke through one gate counts at both within a second.
    async with httpx2.AsyncClient() as http:
        start = time.monotonic()
        gone = await http.delete(
            f"{both[0]}/v1/tasks/{task}",
            headers={"Authorization": f"Bearer {gates.key('host-key')}"},
        )
    assert gone.status_code == 204
    for address in both:
        async with agent(address, token) as client:
            with pytest.raises(ToolError, match="task_revoked"):
                await client.call_tool("lookup", {"number": CALLS})
    assert time.monotonic() - start < 1


async def test_ac18(gates: Stack, tools: ToolServer) -> None:
    balancer, dying = gates.address("balancer"), gates.address("gate-2")
    _, token = await new_task(balancer, TOOLS, key=gates.key("host-key"))
    numbers = iter(range(1_000_000))
    ended: list[tuple[int, float, str]] = []
    """Number, time of the answer, and what went wrong, if anything did."""
    stop = asyncio.Event()

    async def one_agent() -> None:
        # A task of its own, because one task may make only 2,000 calls.
        _, mine = await new_task(balancer, TOOLS, key=gates.key("host-key"))
        while not stop.is_set():
            try:
                async with agent(balancer, mine) as client:
                    while not stop.is_set():
                        number, wrong = next(numbers), "cancelled"
                        try:
                            await client.call_tool("lookup", {"number": number})
                            wrong = ""
                        except Exception as error:
                            wrong = repr(error)
                            raise
                        finally:
                            ended.append((number, time.monotonic(), wrong))
                        await asyncio.sleep(0.02)
            except Exception:  # noqa: BLE001
                await asyncio.sleep(0.02)  # it is in `ended`; go on as a new agent

    async def left_waiting() -> None:
        with pytest.raises(Exception):  # noqa: B017  the connection breaks in any way
            async with agent(dying, token) as client:
                await client.call_tool("pay")

    async def under_way(number: int) -> bool:
        """A call through nginx that the tool server is still working on when the gate dies."""
        _, mine = await new_task(balancer, TOOLS, key=gates.key("host-key"))
        try:
            async with agent(balancer, mine) as client:
                await client.call_tool("slow", {"number": number})
        except Exception:  # noqa: BLE001  it breaks in any way
            return False
        return True

    load = [asyncio.create_task(one_agent()) for _ in range(10)]
    waiting = asyncio.create_task(left_waiting())
    open_calls = [asyncio.create_task(under_way(number)) for number in range(OPEN)]
    await asyncio.sleep(3)
    assert sum(name == "slow" for name, _ in tools.calls) == OPEN
    query = "SELECT seq, encode(hash, 'hex') AS hash FROM log ORDER BY seq"
    before = await asyncio.to_thread(gates.rows, query)

    killed = time.monotonic()
    await asyncio.to_thread(gates.compose, "kill", "--signal", "SIGKILL", "gate-2")
    dead = time.monotonic()
    await asyncio.sleep(15)
    stop.set()
    tools.release.set()
    succeeded = await asyncio.gather(*open_calls)
    await asyncio.gather(*load, waiting)

    # New calls succeed through the other gate, at the latest after 10 s without any error.
    assert any(not wrong for _, at, wrong in ended if dead < at < dead + 10)
    late = Counter(wrong for _, at, wrong in ended if at > dead + 10)
    assert set(late) == {""}
    assert late[""] > 100
    failed = [(number, wrong) for number, _, wrong in ended if wrong]
    assert len(failed) < 50, failed

    # Nothing that was stored is lost, and the log is still one unbroken chain.
    after = await asyncio.to_thread(gates.rows, query)
    assert len(before) > 100
    assert after[: len(before)] == before
    assert "OK" in await asyncio.to_thread(
        gates.compose, "exec", "-T", "gate", "gate", "audit", "verify"
    )

    # No call arrived twice, and none without a stored decision that allows it.
    arrived = Counter(arguments["number"] for name, arguments in tools.calls if name == "lookup")
    assert set(arrived.values()) == {1}
    assert {number for number, _, wrong in ended if not wrong} <= set(arrived)
    stored = await asyncio.to_thread(
        gates.rows,
        "SELECT (c.args_json::json->>'number')::int AS number, c.tool, c.forward_state, l.verdict"
        " FROM calls c JOIN log l ON l.call_id = c.id AND l.kind = 'decision'",
    )
    assert set(arrived) <= {row["number"] for row in stored if row["verdict"] == "allow"}

    # nginx did not send a call again that was under way at the dead gate. Such a call is marked as
    # one that may have run. Those at the other gate ended as usual.
    slow = Counter(arguments["number"] for name, arguments in tools.calls if name == "slow")
    assert slow == Counter(range(OPEN))
    states = {row["number"]: row["forward_state"] for row in stored if row["tool"] == "slow"}
    assert states == {n: "done" if succeeded[n] else "unknown" for n in range(OPEN)}
    assert 0 < sum(succeeded) < OPEN
    # What waited for a person there never ran.
    assert [row["forward_state"] for row in stored if row["tool"] == "pay"] == ["blocked"]
    assert not [row for row in stored if row["forward_state"] == "forwarding"]
    print(
        f"\n{len(ended)} calls, {len(failed)} failed: {Counter(wrong for _, wrong in failed)};"
        f" the kill took {dead - killed:.1f} s; first success after it:"
        f" {min(at for _, at, wrong in ended if not wrong and at > dead) - dead:.2f} s later"
    )
