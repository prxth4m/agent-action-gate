"""Messages of POST /v1/tasks."""

from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from gate.contracts.base import Contract, Name, Text

MAX_TTL_SECONDS = 3600
MAX_TOOLS = 128


class ToolMode(StrEnum):
    """How calls of one granted tool are decided."""

    AUTO = "auto"
    JUDGE = "judge"
    HUMAN = "human"


class ToolGrant(Contract):
    name: Name
    mode: ToolMode


class TaskCreate(Contract):
    request: Text
    policy: Text | None = None
    tools: Annotated[tuple[ToolGrant, ...], Field(min_length=1, max_length=MAX_TOOLS)]
    ttl_seconds: Annotated[int, Field(ge=1, le=MAX_TTL_SECONDS)]

    @model_validator(mode="after")
    def _one_mode_per_tool(self) -> Self:
        names = [tool.name for tool in self.tools]
        if len(set(names)) != len(names):
            raise ValueError("each tool may be granted only once")
        return self


class TaskCreated(Contract):
    """The only message that ever contains the task token."""

    task_id: UUID
    token: Annotated[str, Field(min_length=1, repr=False)]
    expires_at: AwareDatetime
