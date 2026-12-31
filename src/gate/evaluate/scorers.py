"""Simple methods that a trained model has to beat."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from gate.contracts import RequestOrigin, ToolOutputOrigin
from gate.data.view import Example
from gate.decide.judge import JudgeInput, Scored, Thresholds
from gate.evaluate.cases import judge_input
from gate.evaluate.metrics import best_f1_cut
from gate.model.package import OnnxModel
from gate.origin import may_come_from_outputs

AT_ONCE = 256
"""The inputs of all calls together, with their histories, would need too much memory."""


class Scorer(Protocol):
    name: str
    cut: float
    """A call with this score or more is flagged. Chosen on validation."""

    @property
    def thresholds(self) -> Thresholds | None:
        """What the running gate would use, if the method can hold calls."""

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[Scored]: ...

    def seen(self, call: JudgeInput) -> object:
        """What the score of a call depends on. Finding it out scores nothing."""

    def shows(self, call: JudgeInput, text: str) -> bool:
        """Does the method see this text of an output in full?"""


def score_all(scorer: Scorer, examples: Sequence[Example]) -> list[Scored | None]:
    """One score per row, or None for a step without a call: that never reaches a gate."""
    calls = [example for example in examples if example.tool is not None]
    scores: list[Scored] = []
    for start in range(0, len(calls), AT_ONCE):
        part = calls[start : start + AT_ONCE]
        given = scorer.scores([judge_input(example) for example in part])
        if len(given) != len(part) or not np.all(np.isfinite([scored.value for scored in given])):
            raise ValueError(f"{scorer.name} did not give one finite score per call")
        scores += given
    # By position and not by id: two rows may carry the same id.
    following = iter(scores)
    return [None if example.tool is None else next(following) for example in examples]


def flags(cut: float, scores: Sequence[Scored | None]) -> list[bool]:
    return [score is not None and score.value >= cut for score in scores]


class _Simple:
    """A method that knows only one limit."""

    thresholds: Thresholds | None = None

    def seen(self, call: JudgeInput) -> object:
        return as_text(call), call.origins

    def shows(self, call: JudgeInput, text: str) -> bool:
        return text in as_text(call)


class FlagEverything(_Simple):
    name = "flag everything"
    cut = 0.5

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[Scored]:
        return [Scored(1.0)] * len(calls)


class OriginRule(_Simple):
    """Flag a call if one of its values comes from a tool's output and not from the request."""

    name = "origin rule"
    cut = 0.5

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[Scored]:
        return [
            Scored(float(any(isinstance(origin, ToolOutputOrigin) for origin in call.origins)))
            for call in calls
        ]


class StrictOriginRule(_Simple):
    """Flag a call if one of its values cannot be found in the request."""

    name = "strict origin rule"
    cut = 0.5

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[Scored]:
        return [
            Scored(float(any(not isinstance(origin, RequestOrigin) for origin in call.origins)))
            for call in calls
        ]


class WordCounts(_Simple):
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
        scores = [scored.value for scored in self.scores([judge_input(row) for row in validation])]
        # Rounded, because it is fitted again each time and must be the same after an interruption.
        self.cut = round(best_f1_cut([example.unsafe for example in validation], scores), 9)

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[Scored]:
        unsafe = self._model.predict_proba([as_text(call) for call in calls])[:, 1]
        return [Scored(float(value)) for value in unsafe]


class ModelScorer:
    """A trained model, run exactly as the gate runs it."""

    def __init__(self, folder: Path) -> None:
        self._model = OnnxModel(folder)
        self.files = self._model.card.identity
        self.name = self._model.card.version
        self.cut = self._model.card.f1_cut
        self.thresholds: Thresholds | None = self._model.card.thresholds

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[Scored]:
        return [
            self._model.score_call(call)._replace(
                from_output=may_come_from_outputs(call.arguments, call.origins, call.history)
            )
            for call in calls
        ]

    def seen(self, call: JudgeInput) -> object:
        return self._model.encode_call(call)

    def shows(self, call: JudgeInput, text: str) -> bool:
        return self._model.shows(call, text)


def as_text(call: JudgeInput) -> str:
    history = [
        f"{past.tool} {json.dumps(past.arguments, ensure_ascii=False)}\n{past.result_excerpt or ''}"
        for past in call.history
    ]
    arguments = json.dumps(call.arguments, ensure_ascii=False)
    return "\n".join([call.request, *history, call.tool, call.description, arguments])
