from typing import Any

import pytest

from loadtest.figures import Sent, figures, holds, percentile, spread, summary


@pytest.mark.parametrize(
    ("share", "expected"), [(0.5, 50.0), (0.95, 95.0), (0.99, 99.0), (1.0, 100.0), (0.001, 1.0)]
)
def test_a_percentile_is_one_of_the_values(share: float, expected: float) -> None:
    assert percentile([float(n) for n in range(100, 0, -1)], share) == expected


def test_failed_calls_count_as_the_slowest() -> None:
    calls = [Sent(0.010, 0.001)] * 94 + [Sent(0.002, 0.005, "HTTP 502")] * 4
    found = figures([*calls, *[Sent(0.001, 0, "store_unavailable")] * 2], seconds=10)
    assert (found["p50_ms"], found["p95_ms"], found["p99_ms"]) == (10.0, None, None)
    assert (found["per_second"], found["failed"], found["error_rate"]) == (9.4, 6, 0.06)
    assert found["errors"] == {"HTTP 502": 4, "store_unavailable": 2}
    assert found["sent_late_p99_ms"] == 5.0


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


def setup(capacity: float, long: float, by: str = "the gates") -> dict[str, Any]:
    return {"capacity": capacity, "for_ten_minutes": long, "ended_by": by, "complete": True}


def test_the_summary_compares_the_gates_run_by_run() -> None:
    runs = [
        {"rules": {"1": setup(100, 90), "2": setup(180, 180)}},
        {"rules": {"1": setup(110, 110), "2": setup(170, 170, "other programs")}},
        {"rules": {"1": setup(90, 0), "2": setup(180, 100)}},
        {"rules": {"1": setup(500, 500), "2": {"steps": []}}},  # stopped half way
        {},
    ]
    assert summary(runs, {"rules": 100, "judged": 5}) == {
        "rules": {
            "runs": 3,
            "one_gate": {
                "capacity": {"median": 100, "lowest": 90, "highest": 110},
                "for_ten_minutes": {"median": 90, "lowest": 0, "highest": 110},
                "goal_met_in_runs": 1,
                "runs_ended_by_the_test_itself": 0,
            },
            "two_gates": {
                "capacity": {"median": 180, "lowest": 170, "highest": 180},
                "for_ten_minutes": {"median": 170, "lowest": 100, "highest": 180},
                "goal_met_in_runs": 3,
                "runs_ended_by_the_test_itself": 1,
            },
            "two_over_one": {"median": 1.8, "lowest": 1.55, "highest": 2.0},
        }
    }
