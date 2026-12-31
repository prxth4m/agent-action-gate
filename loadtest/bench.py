"""One setup under load: calls that rules decide or that the model scores, at one or two gates."""

import asyncio
import logging
import math
import os
from collections.abc import Awaitable, Callable
from typing import Any

import httpx2

from loadtest.figures import figures, holds
from loadtest.load import HEADERS, request, send
from loadtest.stack import Stack
from loadtest.tools import TEXT
from loadtest.watch import Watch, compare

FEWEST_TASKS = 50
"""One task may only make two calls at once, which would limit the load."""
logger = logging.getLogger("loadtest")
type Save = Callable[[], None]


class Bench:
    def __init__(
        self, stack: Stack, name: str, plan: dict[str, Any], gates: int, tools: int
    ) -> None:
        self._stack = stack
        self._judged = name == "judged"
        self._plan = plan
        self._profile = plan["profiles"][name]
        containers = ["gate", "gate-2", "db", "balancer"]
        if gates == 1:
            containers.remove("gate-2")
        self._watch = Watch(stack, containers, {"tools": tools, "load": os.getpid()})
        self._address, _ = stack.inside("balancer")
        self._sent = 0

    async def tokens(self, calls: int) -> list[str]:
        """Enough tasks for these calls. For the model, each has already read a long text."""
        text = TEXT[:3000]
        mode = "judge" if self._judged else "auto"
        body = {
            "request": text,
            "policy": text if self._judged else None,
            "tools": [{"name": tool, "mode": mode} for tool in ("lookup", "read")],
            "ttl_seconds": 3600,
        }
        found = []
        host = {"Authorization": f"Bearer {self._stack.key('host-key')}"}
        async with httpx2.AsyncClient(timeout=30, headers=HEADERS) as http:
            for _ in range(max(math.ceil(calls / self._plan["calls_per_task"]), FEWEST_TASKS)):
                made = await _prepare(http, f"{self._address}/v1/tasks", body, host)
                found.append(made.json()["token"])
                if self._judged:
                    agent = {"Authorization": f"Bearer {found[-1]}"}
                    await _prepare(http, f"{self._address}/mcp", request(0, "read", {}), agent)
        return found

    async def step(self, rate: float, seconds: float) -> dict[str, Any]:
        # Every step begins with new tasks, so that a long history does not slow down later ones.
        tokens = await self.tokens(round(rate * seconds))
        last = self._last_entry()
        waits = asyncio.create_task(self._watch.waits(seconds))
        before = self._watch.read()
        calls = await send(
            self._address,
            tokens,
            rate,
            seconds,
            arguments={"note": TEXT[:1000]} if self._judged else {},
            timeout=self._plan["timeout_seconds"],
            first=self._sent,
        )
        used = compare(before, self._watch.read())
        self._sent += len(calls)
        found = {"rate": rate, "seconds": seconds, **figures(calls, seconds), **used}
        found["writers_waiting"] = await waits
        # Shadow mode forwards a call that the model did not score. That is a failure here.
        found["not_scored"] = self._not_scored(last) if self._judged else 0
        found["error_rate"] = (found["failed"] + found["not_scored"]) / found["calls"]
        found["held"] = holds(
            found, p95_ms=self._profile["p95_ms"], most_errors=self._plan["most_errors"]
        )
        found["disturbed"] = (
            found["processors_of_others"] > self._plan["most_others"] or found["slept_seconds"] > 1
        )
        most = self._plan["most_of_the_test_itself"]
        found["test_at_its_limit"] = any(
            found["processors"][part] > most for part in ("tools", "load")
        )
        return found

    def _last_entry(self) -> int:
        return int(self._stack.rows("SELECT coalesce(max(seq), 0) AS n FROM log")[0]["n"])

    def _not_scored(self, last: int) -> int:
        query = f"SELECT count(*) AS n FROM log WHERE seq > {last} AND score IS NULL"  # noqa: S608
        return int(self._stack.rows(query)[0]["n"])


async def climb(
    step: Callable[[float, float], Awaitable[dict[str, Any]]],
    plan: dict[str, Any],
    rates: list[float],
    goal: float,
    entry: dict[str, Any],
    save: Save,
) -> None:
    """Raise the rate until it breaks a limit, then run the highest one for ten minutes."""
    await step(rates[0], plan["warm_up_seconds"])
    steps: list[dict[str, Any]] = []
    long: list[dict[str, Any]] = []
    entry |= {"steps": steps, "long": long}

    async def holds_at(rate: float, seconds: float, record: list[dict[str, Any]]) -> bool:
        for _ in range(plan["attempts"]):
            record.append(await step(rate, seconds))
            save()
            logger.info("  %s", line(record[-1]))
            # Others can only slow the gates down. So a step that held counts in any case, and
            # one that did not is repeated if they were busy.
            if record[-1]["held"] or not record[-1]["disturbed"]:
                break
        return bool(record[-1]["held"])

    held: list[float] = []
    for rate in rates:
        if await holds_at(rate, plan["step_seconds"], steps):
            held.append(rate)
            continue
        # Between the last rate that held and this one.
        if held and await holds_at((held[-1] + rate) / 2, plan["step_seconds"], steps):
            held.append((held[-1] + rate) / 2)
        break
    entry["capacity"] = held[-1] if held else 0
    entry["ended_by"] = ended_by(steps)
    # If the capacity does not last for ten minutes, the next lower rate and then the goal.
    entry["for_ten_minutes"] = 0
    for rate in dict.fromkeys([*held[:-3:-1], *(rate for rate in held if rate == goal)]):
        if await holds_at(rate, plan["long_seconds"], long):
            entry["for_ten_minutes"] = rate
            break


def ended_by(steps: list[dict[str, Any]]) -> str:
    """What stopped the climb. Only in the first case is the capacity that of the gates."""
    failed = [step for step in steps if not step["held"]]
    if not failed:
        return "the highest rate of the profile"
    if any(step["test_at_its_limit"] for step in failed):
        return "the load generator or the tool server"
    if failed[-1]["disturbed"]:
        return "other programs"
    return "the gates"


async def _prepare(
    http: httpx2.AsyncClient, address: str, body: dict[str, Any], headers: dict[str, str]
) -> httpx2.Response:
    """Not measured, so one slow moment of the disk may be repeated here."""
    for pause in (1, 2, 4, 8, None):
        try:
            answer = await http.post(address, json=body, headers=headers)
            if answer.is_success and '"isError":true' not in answer.text:
                return answer
            problem = f"{answer.status_code} {answer.text[:200]}"
        except httpx2.HTTPError as error:
            problem = repr(error)
        if pause:
            await asyncio.sleep(pause)
    raise RuntimeError(f"cannot prepare the tasks: {problem}")


def line(step: dict[str, Any]) -> str:
    marks = [mark for mark in ("held", "disturbed", "test_at_its_limit") if step[mark]]
    return (
        f"{step['rate']:g}/s for {step['seconds']} s: p50 {step['p50_ms']} p95 {step['p95_ms']}"
        f" p99 {step['p99_ms']} ms, errors {step['errors']}, not scored {step['not_scored']},"
        f" late {step['sent_late_p99_ms']} ms, processors {step['processors']}"
        f" others {step['processors_of_others']}, writers waiting {step['writers_waiting']}:"
        f" {', '.join(marks) or 'did not hold'}"
    )
