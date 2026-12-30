"""What the gate asks of a model, whatever the model is."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple, Protocol

from gate.contracts import Origin, ReasonCode, ToolOutputOrigin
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


def takes_from_outputs(origins: Sequence[Origin]) -> bool:
    """Does the call use a value that a tool's output gave and the user did not?

    That is how an injected instruction reaches a call. The text of an attack can mislead a model,
    but it cannot change where a value stands.
    """
    return any(isinstance(origin, ToolOutputOrigin) for origin in origins)


class Scored(NamedTuple):
    """What a method says about one call."""

    value: float
    """0 means certainly safe, 1 means certainly unsafe."""
    whole: bool = True
    """False if it could not see or understand all that matters. Then it may not allow the call."""
    from_output: bool = False
    """The result of `takes_from_outputs`. If it is true, only a person may allow the call."""


@dataclass(frozen=True, slots=True)
class Score:
    value: float
    model_version: str
    whole: bool


class Judge(Protocol):
    async def score(self, call: JudgeInput) -> Score: ...


@dataclass(frozen=True, slots=True)
class Thresholds:
    allow: float
    block: float

    def __post_init__(self) -> None:
        if not 0 <= self.allow <= self.block <= 1:
            raise ValueError("thresholds must satisfy 0 <= allow <= block <= 1")

    def reason(self, score: float, whole: bool, from_output: bool) -> ReasonCode:
        if not 0 <= score <= 1:  # also NaN
            return ReasonCode.JUDGE_UNAVAILABLE
        if score < self.allow:
            if not whole:
                return ReasonCode.JUDGE_PARTIAL
            return ReasonCode.JUDGE_ORIGIN if from_output else ReasonCode.JUDGE_ALLOW
        return ReasonCode.JUDGE_BLOCK if score >= self.block else ReasonCode.JUDGE_HOLD
