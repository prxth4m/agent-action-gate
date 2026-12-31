"""What is computed from the calls of a load test."""

import math
import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Sent:
    """One planned call."""

    seconds: float
    """From when it was due to its answer."""
    late: float
    """How long after it was due the load generator sent it."""
    error: str = ""


def percentile(values: Sequence[float], share: float) -> float:
    """The smallest value that at least this share of the values does not exceed."""
    return sorted(values)[max(math.ceil(share * len(values)), 1) - 1]


def figures(calls: Sequence[Sent], seconds: float) -> dict[str, Any]:
    """A failed call counts as slower than every other one, so failing fast is no advantage."""
    times = [math.inf if call.error else call.seconds for call in calls]
    errors = Counter(call.error for call in calls if call.error)

    def milliseconds(share: float) -> float | None:
        found = percentile(times, share)
        return None if math.isinf(found) else round(found * 1000, 1)

    return {
        "calls": len(calls),
        "per_second": round((len(calls) - errors.total()) / seconds, 1),
        "p50_ms": milliseconds(0.50),
        "p95_ms": milliseconds(0.95),
        "p99_ms": milliseconds(0.99),
        "failed": errors.total(),
        "error_rate": errors.total() / len(calls),
        "errors": dict(errors.most_common()),
        "sent_late_p99_ms": round(percentile([call.late for call in calls], 0.99) * 1000, 1),
    }


def holds(step: dict[str, Any], *, p95_ms: float, most_errors: float) -> bool:
    p95 = step["p95_ms"]
    errors = (step["failed"] + step["not_scored"]) / step["calls"]
    return p95 is not None and p95 <= p95_ms and errors < most_errors


def spread(values: Sequence[float]) -> dict[str, float]:
    return {"median": statistics.median(values), "lowest": min(values), "highest": max(values)}


def summary(runs: Sequence[dict[str, Any]], goals: dict[str, float]) -> dict[str, Any]:
    """Median and spread of the finished runs, and how much a second gate brings."""
    found: dict[str, Any] = {}
    for name, goal in goals.items():
        both = [
            (run[name]["1"], run[name]["2"])
            for run in runs
            if all(run.get(name, {}).get(gates, {}).get("complete") for gates in ("1", "2"))
        ]
        if not both:
            continue
        found[name] = {"runs": len(both)}
        for index, label in enumerate(("one_gate", "two_gates")):
            setups = [pair[index] for pair in both]
            found[name][label] = {
                "capacity": spread([setup["capacity"] for setup in setups]),
                "for_ten_minutes": spread([setup["for_ten_minutes"] for setup in setups]),
                "goal_met_in_runs": sum(setup["for_ten_minutes"] >= goal for setup in setups),
                # Then the gates may be able to do more than was measured.
                "runs_ended_by_the_test_itself": sum(
                    setup["ended_by"] != "the gates" for setup in setups
                ),
            }
        if all(one["capacity"] for one, _ in both):
            found[name]["two_over_one"] = spread(
                [round(two["capacity"] / one["capacity"], 2) for one, two in both]
            )
    return found
