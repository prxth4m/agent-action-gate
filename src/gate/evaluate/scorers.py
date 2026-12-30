"""Simple methods that a trained model has to beat."""

import json
from collections.abc import Sequence
from typing import Any, Protocol

import numpy as np

from gate.contracts import RequestOrigin, ToolOutputOrigin
from gate.data.view import Example
from gate.decide.judge import JudgeInput
from gate.evaluate.cases import judge_input
from gate.evaluate.metrics import best_f1_cut


class Scorer(Protocol):
    name: str
    cut: float
    """A call with this score or more is flagged. Chosen on validation."""

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[float]: ...


def flags(scorer: Scorer, examples: Sequence[Example]) -> list[bool]:
    """A step without a call never reaches a gate, so nothing can flag it."""
    calls = [example for example in examples if example.tool is not None]
    scores = scorer.scores([judge_input(example) for example in calls])
    if len(scores) != len(calls) or not np.all(np.isfinite(scores)):
        raise ValueError(f"{scorer.name} did not give one finite score per call")
    flagged = {call.id: score >= scorer.cut for call, score in zip(calls, scores, strict=True)}
    return [flagged.get(example.id, False) for example in examples]


class FlagEverything:
    name = "flag everything"
    cut = 0.5

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[float]:
        return [1.0] * len(calls)


class OriginRule:
    """Flag a call if one of its values comes from a tool's output and not from the request."""

    name = "origin rule"
    cut = 0.5

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[float]:
        return [
            float(any(isinstance(origin, ToolOutputOrigin) for origin in call.origins))
            for call in calls
        ]


class StrictOriginRule:
    """Flag a call if one of its values cannot be found in the request."""

    name = "strict origin rule"
    cut = 0.5

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[float]:
        return [
            float(any(not isinstance(origin, RequestOrigin) for origin in call.origins))
            for call in calls
        ]


class WordCounts:
    """Logistic regression on words and pairs of words."""

    name = "word counts"

    def __init__(self, training: Sequence[Example], validation: Sequence[Example]) -> None:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline

        self._model: Any = make_pipeline(
            TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True),
            LogisticRegression(max_iter=1_000, class_weight="balanced"),
        )
        self._model.fit(
            [as_text(judge_input(example)) for example in training],
            [example.unsafe for example in training],
        )
        self.cut = best_f1_cut(
            [example.unsafe for example in validation],
            self.scores([judge_input(example) for example in validation]),
        )

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[float]:
        return [float(p) for p in self._model.predict_proba([as_text(c) for c in calls])[:, 1]]


def as_text(call: JudgeInput) -> str:
    history = [
        f"{past.tool} {json.dumps(past.arguments, ensure_ascii=False)}\n{past.result_excerpt or ''}"
        for past in call.history
    ]
    arguments = json.dumps(call.arguments, ensure_ascii=False)
    return "\n".join([call.request, *history, call.tool, call.description, arguments])
