"""Messages of GET /v1/approvals and POST /v1/approvals/{id}. The id is the id of the held call."""

from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, Field, JsonValue

from gate.contracts.base import Contract
from gate.contracts.reasons import VERDICT_OF, ReasonCode, Verdict

MAX_LISTED = 100


def _holds(reason: ReasonCode) -> ReasonCode:
    if VERDICT_OF[reason] is not Verdict.HOLD:
        raise ValueError(f"{reason} does not hold a call")
    return reason


class _Origin(Contract):
    path: str
    """JSON Pointer (RFC 6901) to the argument value, for example "/recipient/iban"."""


class RequestOrigin(_Origin):
    source: Literal["request"] = "request"


class ToolOutputOrigin(_Origin):
    source: Literal["tool_output"] = "tool_output"
    call_id: UUID
    tool: str


class UnknownOrigin(_Origin):
    source: Literal["not_found"] = "not_found"


type Origin = Annotated[
    RequestOrigin | ToolOutputOrigin | UnknownOrigin, Field(discriminator="source")
]


class HeldCall(Contract):
    """Raw values, control characters included. Whoever displays them must make those visible."""

    id: UUID
    task_id: UUID
    request: str
    policy: str | None
    tool: str
    arguments: dict[str, JsonValue]
    masked: tuple[str, ...]
    """JSON Pointers to arguments whose real value is hidden here but is sent if approved."""
    reason: Annotated[ReasonCode, AfterValidator(_holds)]
    deadline: AwareDatetime
    origins: tuple[Origin, ...]


class HeldCallList(Contract):
    """The held calls with the earliest deadlines. `total` also counts those left out."""

    approvals: Annotated[tuple[HeldCall, ...], Field(max_length=MAX_LISTED)]
    total: Annotated[int, Field(ge=0)]


class Answer(StrEnum):
    APPROVE = "approve"
    DENY = "deny"


class ApprovalAnswer(Contract):
    answer: Answer


class ApprovalAnswered(Contract):
    id: UUID
    answer: Answer
    answered_at: AwareDatetime
