"""What is computed from the calls of a load test."""

import math
import statistics
from collections.abc import Sequence
from typing import Any


def percentile(values: Sequence[float], share: float) -> float:
    """The smallest value that at least this share of the values does not exceed."""
    return sorted(values)[max(math.ceil(share * len(values)), 1) - 1]


def figures(times: Sequence[float | None], seconds: float) -> dict[str, Any]:
    """One entry per planned call: seconds from when it was due to its answer, None if it failed.

    A failed call counts as slower than every other one, so that failing fast is no advantage.
    """
    each = [math.inf if time is None else time for time in times]
    failed = sum(time is None for time in times)

    def milliseconds(share: float) -> float | None:
        found = percentile(each, share)
        return None if math.isinf(found) else round(found * 1000, 1)

    return {
        "calls": len(times),
        "per_second": round((len(times) - failed) / seconds, 1),
        "p50_ms": milliseconds(0.50),
        "p95_ms": milliseconds(0.95),
        "p99_ms": milliseconds(0.99),
        "failed": failed,
        "error_rate": failed / len(times),
    }


def holds(step: dict[str, Any], *, p95_ms: float, most_errors: float) -> bool:
    p95 = step["p95_ms"]
    errors = (step["failed"] + step["not_scored"]) / step["calls"]
    return p95 is not None and p95 <= p95_ms and errors < most_errors


def spread(values: Sequence[float]) -> dict[str, float]:
    return {"median": statistics.median(values), "lowest": min(values), "highest": max(values)}
