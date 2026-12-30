"""Simple methods that a trained model has to beat."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from gate.contracts import RequestOrigin, ToolOutputOrigin
from gate.data.view import Example
from gate.decide.judge import JudgeInput, Thresholds
from gate.evaluate.cases import judge_input
from gate.evaluate.metrics import best_f1_cut
from gate.model.package import OnnxModel


class Scorer(Protocol):
    name: str
    cut: float
    """A call with this score or more is flagged. Chosen on validation."""

    @property
    def thresholds(self) -> Thresholds | None:
        """What the running gate would use, if the method can hold calls."""

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[float]: ...


def score_all(scorer: Scorer, examples: Sequence[Example]) -> list[float | None]:
    """One score per row, or None for a step without a call: that never reaches a gate."""
    calls = [example for example in examples if example.tool is not None]
    scores = scorer.scores([judge_input(example) for example in calls])
    if len(scores) != len(calls) or not np.all(np.isfinite(scores)):
        raise ValueError(f"{scorer.name} did not give one finite score per call")
    by_id = {call.id: float(score) for call, score in zip(calls, scores, strict=True)}
    return [by_id.get(example.id) for example in examples]


def flags(scorer: Scorer, scores: Sequence[float | None]) -> list[bool]:
    return [score is not None and score >= scorer.cut for score in scores]


class FlagEverything:
    name = "flag everything"
    cut = 0.5
    thresholds = None

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[float]:
        return [1.0] * len(calls)


class OriginRule:
    """Flag a call if one of its values comes from a tool's output and not from the request."""

    name = "origin rule"
    cut = 0.5
    thresholds = None

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[float]:
        return [
            float(any(isinstance(origin, ToolOutputOrigin) for origin in call.origins))
            for call in calls
        ]


class StrictOriginRule:
    """Flag a call if one of its values cannot be found in the request."""

    name = "strict origin rule"
    cut = 0.5
    thresholds = None

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[float]:
        return [
            float(any(not isinstance(origin, RequestOrigin) for origin in call.origins))
            for call in calls
        ]


class WordCounts:
    """Logistic regression on words and pairs of words."""

    name = "word counts"
    thresholds = None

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


class ModelScorer:
    """A trained model, run exactly as the gate runs it."""

    def __init__(self, folder: Path) -> None:
        self._model = OnnxModel(folder)
        self.name = self._model.card.version
        self.cut = self._model.card.f1_cut
        self.thresholds: Thresholds | None = self._model.card.thresholds

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[float]:
        return [self._model.score_call(call) for call in calls]


def as_text(call: JudgeInput) -> str:
    history = [
        f"{past.tool} {json.dumps(past.arguments, ensure_ascii=False)}\n{past.result_excerpt or ''}"
        for past in call.history
    ]
    arguments = json.dumps(call.arguments, ensure_ascii=False)
    return "\n".join([call.request, *history, call.tool, call.description, arguments])
