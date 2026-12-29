"""The messages and codes of the gate's public interface. DESIGN.md section 5 describes them."""

from gate.contracts.approvals import (
    MAX_LISTED,
    Answer,
    ApprovalAnswer,
    ApprovalAnswered,
    HeldCall,
    HeldCallList,
    Origin,
    RequestOrigin,
    ToolOutputOrigin,
    UnknownOrigin,
)
from gate.contracts.errors import STATUS_OF, ErrorBody, ErrorCode, ErrorDetail, invalid_request
from gate.contracts.reasons import VERDICT_OF, ReasonCode, Verdict, tool_error_text
from gate.contracts.tasks import (
    MAX_TTL_SECONDS,
    TaskCreate,
    TaskCreated,
    ToolGrant,
    ToolMode,
)

__all__ = [
    "MAX_LISTED",
    "MAX_TTL_SECONDS",
    "STATUS_OF",
    "VERDICT_OF",
    "Answer",
    "ApprovalAnswer",
    "ApprovalAnswered",
    "ErrorBody",
    "ErrorCode",
    "ErrorDetail",
    "HeldCall",
    "HeldCallList",
    "Origin",
    "ReasonCode",
    "RequestOrigin",
    "TaskCreate",
    "TaskCreated",
    "ToolGrant",
    "ToolMode",
    "ToolOutputOrigin",
    "UnknownOrigin",
    "Verdict",
    "invalid_request",
    "tool_error_text",
]
