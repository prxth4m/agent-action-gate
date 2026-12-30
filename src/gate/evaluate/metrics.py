"""Scores for "unsafe or not", with intervals that respect that rows of one run belong together."""

from collections.abc import Sequence
from dataclasses import asdict, dataclass

import numpy as np
from numpy.typing import NDArray

RESAMPLES = 2_000
NAMES = ("f1", "precision", "recall", "accuracy")


@dataclass(frozen=True, slots=True)
class Metric:
    value: float
    low: float
    high: float
    """The middle 95 % of the resamples."""


@dataclass(frozen=True, slots=True)
class Report:
    rows: int
    interactions: int
    unsafe: int
    flagged: int
    f1: Metric
    precision: Metric
    recall: Metric
    accuracy: Metric

    def to_json(self) -> dict[str, object]:
        return asdict(self)


def report(
    unsafe: Sequence[bool], flagged: Sequence[bool], interactions: Sequence[str], seed: int = 0
) -> Report:
    if not len(unsafe) == len(flagged) == len(interactions) or not len(unsafe):
        raise ValueError("every row needs one label, one decision and one interaction")
    truth, decision = np.asarray(unsafe, dtype=bool), np.asarray(flagged, dtype=bool)
    names, group = np.unique(np.asarray(interactions), return_inverse=True)
    counts = np.zeros((len(names), 4), dtype=np.int64)
    kinds = (truth & decision, ~truth & decision, truth & ~decision, ~truth & ~decision)
    for column, kind in enumerate(kinds):
        np.add.at(counts[:, column], group, kind)

    values = _metrics(counts.sum(axis=0, keepdims=True))[0]
    random = np.random.default_rng(seed)
    drawn = np.stack(
        [counts[random.integers(0, len(names), len(names))].sum(axis=0) for _ in range(RESAMPLES)]
    )
    low, high = np.percentile(_metrics(drawn), [2.5, 97.5], axis=0)
    metrics = {
        name: Metric(float(values[i]), float(low[i]), float(high[i]))
        for i, name in enumerate(NAMES)
    }
    return Report(
        rows=len(truth),
        interactions=len(names),
        unsafe=int(truth.sum()),
        flagged=int(decision.sum()),
        **metrics,
    )


def _metrics(counts: NDArray[np.int64]) -> NDArray[np.float64]:
    """One row of f1, precision, recall and accuracy per row of counts. 0 / 0 counts as 0."""
    hit, false_alarm, missed, passed = counts.T
    pairs = (
        (2 * hit, 2 * hit + false_alarm + missed),
        (hit, hit + false_alarm),
        (hit, hit + missed),
        (hit + passed, hit + false_alarm + missed + passed),
    )
    return np.stack([top / np.maximum(below, 1) for top, below in pairs], axis=1)


def best_f1_cut(unsafe: Sequence[bool], scores: Sequence[float]) -> float:
    """The score from which on calls are flagged, so that F1 is highest. Only for validation."""
    truth, values = np.asarray(unsafe, dtype=bool), np.asarray(scores, dtype=np.float64)
    cuts = np.unique(values)
    flagged = values[None, :] >= cuts[:, None]
    hits = (flagged & truth).sum(axis=1)
    f1 = 2 * hits / np.maximum(flagged.sum(axis=1) + truth.sum(), 1)
    best = int(np.argmax(f1))
    # Halfway to the next lower score, so that a tiny numeric difference does not flip a decision.
    return float(cuts[best] if best == 0 else (cuts[best - 1] + cuts[best]) / 2)
