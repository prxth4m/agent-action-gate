import asyncio
import time

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from demo.local import serve
from loadtest.__main__ import summary
from loadtest.figures import figures, holds, percentile, spread
from loadtest.load import send


@pytest.mark.parametrize(
    ("share", "expected"), [(0.5, 50.0), (0.95, 95.0), (0.99, 99.0), (1.0, 100.0), (0.001, 1.0)]
)
def test_a_percentile_is_one_of_the_values(share: float, expected: float) -> None:
    assert percentile([float(n) for n in range(100, 0, -1)], share) == expected


def test_failed_calls_count_as_the_slowest() -> None:
    found = figures([0.010] * 94 + [None] * 6, seconds=10)
    assert (found["p50_ms"], found["p95_ms"], found["p99_ms"]) == (10.0, None, None)
    assert (found["per_second"], found["error_rate"]) == (9.4, 0.06)


@pytest.mark.parametrize(
    ("p95", "failed", "not_scored", "expected"),
    [
        (50.0, 0, 0, True),
        (50.0, 4, 5, True),
        (50.1, 0, 0, False),
        (10.0, 10, 0, False),
        (10.0, 0, 10, False),
        (10.0, 5, 5, False),
        (None, 0, 0, False),
    ],
)
def test_a_step_holds_within_both_limits(
    p95: float | None, failed: int, not_scored: int, expected: bool
) -> None:
    step = {"p95_ms": p95, "calls": 10_000, "failed": failed, "not_scored": not_scored}
    assert holds(step, p95_ms=50, most_errors=0.001) is expected


def test_the_spread_of_three_runs() -> None:
    assert spread([200, 180, 220]) == {"median": 200, "lowest": 180, "highest": 220}


def test_the_summary_compares_the_gates_run_by_run() -> None:
    runs = [
        {"rules": {"1": {"capacity": one}, "2": {"capacity": two}}}
        for one, two in ((100, 180), (110, 170), (90, 180))
    ]
    assert summary(runs, ["rules"])["rules"] == {
        "one_gate": {"median": 100, "lowest": 90, "highest": 110},
        "two_gates": {"median": 180, "lowest": 170, "highest": 180},
        "two_over_one": {"median": 1.8, "lowest": 1.55, "highest": 2.0},
    }


@pytest.mark.anyio
async def test_a_stalled_server_does_not_slow_down_the_load_or_hide_its_delay() -> None:
    arrived: list[float] = []

    async def answer(request: Request) -> Response:
        arrived.append(time.perf_counter())
        number = (await request.json())["id"]
        if number < 10:
            await asyncio.sleep(0.5)
        return PlainTextResponse('{"isError":true}' if number == 40 else '{"isError":false}')

    async with serve(Starlette(routes=[Route("/mcp", answer, methods=["POST"])])) as address:
        times = await send(address, ["a", "b"], 50, 1, arguments={}, timeout=5)

    assert len(times) == len(arrived) == 50
    assert max(arrived) - min(arrived) < 1.3  # nobody waited for the slow answers
    assert all(time is not None and time >= 0.5 for time in times[:10])
    assert [index for index, time in enumerate(times) if time is None] == [40]
