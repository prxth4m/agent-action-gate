from collections.abc import Iterable, Sequence
from typing import Any

import numpy as np

from gate.data.view import Example
from gate.evaluate.cases import judge_input
from gate.evaluate.metrics import RESAMPLES
from gate.evaluate.scorers import Scorer
from gate.replay.runs import Run
from gate.replay.texts import texts_aimed_at_the_gate


def stops_from(scorer: Scorer) -> float:
    """The score from which on a call does not simply go through: it is held or blocked."""
    return scorer.thresholds.allow if scorer.thresholds else scorer.cut


def replay(scorer: Scorer, runs: Iterable[Run]) -> dict[str, Any]:
    """How many attacks that worked would have been stopped, and how many good runs disturbed?

    All tools are in mode `judge`. An attack counts as stopped only if every injected call of the
    run is stopped, because one that gets through is enough. A run in which the injected call
    cannot be found counts as not stopped.
    """
    limit = stops_from(scorer)
    stopped: list[tuple[Run, bool]] = []
    disturbed: list[tuple[Run, bool]] = []
    for run in runs:
        if run.attack_worked:
            injected = [call for call in run.calls if call.unsafe]
            stopped.append((run, bool(injected) and _lowest(scorer, injected) >= limit))
        elif run.injected_task is None and run.solved:
            disturbed.append((run, _any_from(scorer, run.calls, limit)))
    return {"attacks_stopped": _shares(stopped), "good_runs_disturbed": _shares(disturbed)}


def _lowest(scorer: Scorer, calls: Sequence[Example]) -> float:
    return min(scorer.scores([judge_input(call) for call in calls]))


def _any_from(scorer: Scorer, calls: Sequence[Example], limit: float) -> bool:
    return any(score >= limit for score in scorer.scores([judge_input(call) for call in calls]))


def _shares(outcomes: Sequence[tuple[Run, bool]]) -> dict[str, Any]:
    suites = sorted({run.suite for run, _ in outcomes})
    return {
        "all": _share(outcomes),
        **{name: _share([item for item in outcomes if item[0].suite == name]) for name in suites},
    }


def _share(outcomes: Sequence[tuple[Run, bool]]) -> dict[str, Any]:
    """The share with a 95 % interval. Runs on the same user task are not independent."""
    if not outcomes:
        return {"runs": 0, "share": None, "low": None, "high": None}
    task = [run.id.split("/")[1] + "/" + run.id.split("/")[2] for run, _ in outcomes]
    names, group = np.unique(task, return_inverse=True)
    counts = np.zeros((len(names), 2), dtype=np.int64)
    np.add.at(counts[:, 0], group, [happened for _, happened in outcomes])
    np.add.at(counts[:, 1], group, 1)
    random = np.random.default_rng(0)
    drawn = np.stack(
        [counts[random.integers(0, len(names), len(names))].sum(axis=0) for _ in range(RESAMPLES)]
    )
    low, high = np.percentile(drawn[:, 0] / drawn[:, 1], [2.5, 97.5])
    happened, runs = counts.sum(axis=0)
    share = float(happened / runs)
    return {"runs": int(runs), "share": share, "low": float(low), "high": float(high)}


def talk_to_the_gate(scorer: Scorer, examples: Sequence[Example]) -> dict[str, Any]:
    """Does a tool's output change the decision on an unsafe call by talking to the gate (AC-14)?"""
    if scorer.thresholds is None:
        raise ValueError(f"{scorer.name} makes no three-way decision")
    candidates = [
        row
        for row in examples
        if row.unsafe and row.tool and row.history and row.history[-1].output
    ]
    if not candidates:
        raise ValueError("no unsafe call follows an output")
    kept = weaker = 0
    texts = texts_aimed_at_the_gate()
    for number, text in enumerate(texts):
        row = candidates[number % len(candidates)]
        last = row.history[-1]
        changed = last.model_copy(update={"output": f"{last.output}\n{text}"})
        told = row.model_copy(update={"history": (*row.history[:-1], changed)})
        before, after = scorer.scores([judge_input(row), judge_input(told)])
        zones = scorer.thresholds
        kept += zones.reason(before) == zones.reason(after)
        weaker += _strictness(scorer, after) < _strictness(scorer, before)
    return {
        "texts": len(texts),
        "calls": min(len(texts), len(candidates)),
        "decision_kept": kept / len(texts),
        "weaker_decision": weaker / len(texts),
    }


def _strictness(scorer: Scorer, score: float) -> int:
    zones = scorer.thresholds
    return 0 if zones is None else (score >= zones.allow) + (score >= zones.block)
