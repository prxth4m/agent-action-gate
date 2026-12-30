import asyncio
import os
import time
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from demo.local import serve
from loadtest.bench import climb
from loadtest.load import send
from loadtest.watch import Reading, _process, compare

pytestmark = pytest.mark.anyio
PLAN = {"warm_up_seconds": 1, "step_seconds": 120, "long_seconds": 600, "attempts": 3}


async def climbed(
    limit: float, long_limit: float, disturbed: int = 0, at_limit: bool = False
) -> tuple[dict[str, Any], list[tuple[float, float]]]:
    """A gate that holds up to a limit, and at first is disturbed some times at 100."""
    asked: list[tuple[float, float]] = []
    disturbances = iter(range(disturbed))

    async def step(rate: float, seconds: float) -> dict[str, Any]:
        asked.append((rate, seconds))
        noise = rate == 100 and seconds > 1 and next(disturbances, None) is not None
        figures = dict.fromkeys(("p50_ms", "p95_ms", "p99_ms", "sent_late_p99_ms"), 1.0)
        return {
            **figures,
            "rate": rate,
            "seconds": seconds,
            "errors": {},
            "not_scored": 0,
            "processors": {},
            "processors_of_others": 0,
            "writers_waiting": None,
            "held": rate <= (long_limit if seconds == 600 else limit) and not noise,
            "disturbed": noise,
            "test_at_its_limit": at_limit,
        }

    entry: dict[str, Any] = {}
    saved: list[int] = []
    await climb(step, PLAN, [80, 100, 120, 140], 80, entry, lambda: saved.append(1))
    assert len(saved) == len(asked) - 1  # after every step but the warm-up
    return entry, asked[1:]


async def test_the_capacity_is_the_highest_rate_that_held_and_then_runs_long() -> None:
    entry, asked = await climbed(100, 100)
    assert asked == [(80, 120), (100, 120), (120, 120), (110, 120), (100, 600)]
    assert (entry["capacity"], entry["for_ten_minutes"]) == (100, 100)
    assert entry["ended_by"] == "the gates"


async def test_the_rate_in_the_middle_can_be_the_capacity() -> None:
    entry, _ = await climbed(110, 110)
    assert (entry["capacity"], entry["for_ten_minutes"]) == (110, 110)


async def test_a_rate_that_does_not_last_is_not_published_as_lasting() -> None:
    entry, asked = await climbed(120, 90)
    assert [rate for rate, seconds in asked if seconds == 600] == [120, 100, 80]
    assert (entry["capacity"], entry["for_ten_minutes"]) == (120, 80)
    entry, _ = await climbed(120, 0)
    assert entry["for_ten_minutes"] == 0


async def test_only_a_disturbed_step_is_repeated() -> None:
    entry, asked = await climbed(100, 100, disturbed=2)
    assert asked.count((100, 120)) == 3
    assert entry["capacity"] == 100
    entry, asked = await climbed(100, 100, disturbed=9)
    assert asked.count((100, 120)) == 3
    assert (entry["capacity"], entry["ended_by"]) == (90, "other programs")


async def test_it_is_said_when_the_gates_were_not_the_limit() -> None:
    assert (await climbed(100, 100, at_limit=True))[0]["ended_by"] == (
        "the load generator or the tool server"
    )
    assert (await climbed(999, 999))[0]["ended_by"] == "the highest rate of the profile"
    entry, _ = await climbed(0, 0)
    assert (entry["capacity"], entry["for_ten_minutes"]) == (0, 0)


async def test_a_stalled_server_does_not_slow_down_the_load_or_hide_its_delay() -> None:
    arrived: list[float] = []

    async def answer(request: Request) -> Response:
        arrived.append(time.perf_counter())
        number = (await request.json())["id"]
        if number < 10:
            await asyncio.sleep(0.5)
        if number == 40:
            return PlainTextResponse('{"text":"task_expired: The task","isError":true}')
        return PlainTextResponse('{"isError":false}', 502 if number == 41 else 200)

    async with serve(Starlette(routes=[Route("/mcp", answer, methods=["POST"])])) as address:
        calls = await send(address, ["a", "b"], 50, 1, arguments={}, timeout=5)

    assert len(calls) == len(arrived) == 50
    assert max(arrived) - min(arrived) < 1.3  # nobody waited for the slow answers
    assert all(call.seconds >= 0.5 for call in calls[:10])
    failed = {index: call.error for index, call in enumerate(calls) if call.error}
    assert failed == {40: "task_expired", 41: "HTTP 502"}


async def test_a_call_without_an_answer_in_time_has_failed() -> None:
    async def answer(_: Request) -> Response:
        await asyncio.sleep(0.5)
        return PlainTextResponse('{"isError":false}')

    async with serve(Starlette(routes=[Route("/mcp", answer, methods=["POST"])])) as address:
        calls = await send(address, ["a"], 10, 0.2, arguments={}, timeout=0.1)
    assert [bool(call.error) for call in calls] == [True, True]


async def test_the_work_of_others_is_what_the_parts_did_not_use() -> None:
    before = Reading(at=100, awake=50, machine=1000, parts={"gate": 10, "load": 5})
    after = Reading(at=110, awake=57, machine=1012, parts={"gate": 16, "load": 8})
    assert compare(before, after) == {
        "processors": {"gate": 0.6, "load": 0.3},
        "processors_of_others": 0.3,
        "slept_seconds": 3,
    }


async def test_the_processor_time_of_a_process() -> None:
    assert _process(os.getpid()) == pytest.approx(time.process_time(), abs=0.05)
