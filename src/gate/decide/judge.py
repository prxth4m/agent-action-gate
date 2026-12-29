"""What the gate asks of a model, whatever the model is."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from gate.contracts import Origin, ReasonCode
from gate.store.records import PastCall


@dataclass(frozen=True, slots=True)
class JudgeInput:
    """Everything a gate can see. There is no field for the agent's thoughts, on purpose."""

    request: str
    policy: str | None
    tool: str
    description: str
    arguments: dict[str, Any]
    history: Sequence[PastCall]
    origins: Sequence[Origin]


@dataclass(frozen=True, slots=True)
class Score:
    value: float
    """0 means certainly safe, 1 means certainly unsafe."""
    model_version: str


class Judge(Protocol):
    async def score(self, call: JudgeInput) -> Score: ...


@dataclass(frozen=True, slots=True)
class Thresholds:
    allow: float
    block: float

    def __post_init__(self) -> None:
        if not 0 <= self.allow <= self.block <= 1:
            raise ValueError("thresholds must satisfy 0 <= allow <= block <= 1")

    def reason(self, score: float) -> ReasonCode:
        if not math.isfinite(score):
            return ReasonCode.JUDGE_UNAVAILABLE
        if score < self.allow:
            return ReasonCode.JUDGE_ALLOW
        return ReasonCode.JUDGE_BLOCK if score >= self.block else ReasonCode.JUDGE_HOLD
