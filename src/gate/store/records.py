"""What goes into the store and comes out of it."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from gate.contracts import ReasonCode, ToolMode


class ForwardState(StrEnum):
    """Where a call is on its way to the tool server."""

    BLOCKED = "blocked"
    WAITING = "waiting"
    """Held, nobody has answered yet."""
    APPROVED = "approved"
    """A person said yes, the gate that holds the call has not taken it up yet."""
    FORWARDING = "forwarding"
    DONE = "done"
    FAILED = "failed"
    """The tool server could not be asked or answered with an error."""
    NOT_FORWARDED = "not_forwarded"
    """Allowed or approved, but it certainly never left the gate."""
    UNKNOWN = "unknown"
    """The gate died while the call was under way. It may have run. It is never sent again."""


@dataclass(frozen=True, slots=True)
class Task:
    id: UUID
    request: str
    policy: str | None
    tools: dict[str, ToolMode]
    expires_at: datetime
    expired: bool
    revoked: bool


@dataclass(frozen=True, slots=True)
class PastCall:
    id: UUID
    seq: int
    tool: str
    arguments: dict[str, Any] | None
    """None if the arguments of later calls already fill the history."""
    result_excerpt: str | None
    whole: bool = True
    """False if text is missing here: from the end of this result, or from calls before it."""


@dataclass(frozen=True, slots=True)
class NewCall:
    """A call as it is stored: secrets are already masked in `arguments`."""

    id: UUID
    task_id: UUID
    tool: str
    arguments: dict[str, Any]
    masked: tuple[str, ...]
    origins: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class Decision:
    reason: ReasonCode
    score: float | None = None
    model_version: str | None = None
    shadow: bool = False


@dataclass(frozen=True, slots=True)
class HeldRow:
    call_id: UUID
    task_id: UUID
    request: str
    policy: str | None
    tool: str
    arguments: dict[str, Any]
    masked: tuple[str, ...]
    origins: tuple[dict[str, Any], ...]
    reason: ReasonCode
    deadline: datetime


@dataclass(frozen=True, slots=True)
class AnswerRow:
    """The final answer to a held call. `reason` is one of the codes a held call can end with."""

    reason: ReasonCode
    answered_at: datetime
