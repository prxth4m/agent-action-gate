"""Verdicts and reason codes. Every stored decision and answer carries exactly one of each."""

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType


class Verdict(StrEnum):
    ALLOW = "allow"
    HOLD = "hold"
    BLOCK = "block"


class ReasonCode(StrEnum):
    RULE_AUTO = "rule_auto"
    RULE_HUMAN = "rule_human"
    JUDGE_ALLOW = "judge_allow"
    JUDGE_HOLD = "judge_hold"
    JUDGE_BLOCK = "judge_block"
    JUDGE_PARTIAL = "judge_partial"
    """The model would allow the call, but did not see all of it, or the task has a policy."""
    JUDGE_ORIGIN = "judge_origin"
    """The model would allow the call, but a value of it stands in an output and not in the request,
    or is found nowhere while a part of an earlier output is not known to the gate."""
    JUDGE_UNAVAILABLE = "judge_unavailable"
    TOOL_NOT_GRANTED = "tool_not_granted"
    CALL_TOO_LARGE = "call_too_large"
    TOO_MANY_CALLS = "too_many_calls"
    TASK_UNKNOWN = "task_unknown"
    TASK_EXPIRED = "task_expired"
    TASK_REVOKED = "task_revoked"
    APPROVAL_GRANTED = "approval_granted"
    APPROVAL_DENIED = "approval_denied"
    APPROVAL_TIMEOUT = "approval_timeout"
    CLIENT_GONE = "client_gone"
    STORE_UNAVAILABLE = "store_unavailable"


VERDICT_OF: Mapping[ReasonCode, Verdict] = MappingProxyType(
    {
        ReasonCode.RULE_AUTO: Verdict.ALLOW,
        ReasonCode.RULE_HUMAN: Verdict.HOLD,
        ReasonCode.JUDGE_ALLOW: Verdict.ALLOW,
        ReasonCode.JUDGE_HOLD: Verdict.HOLD,
        ReasonCode.JUDGE_BLOCK: Verdict.BLOCK,
        ReasonCode.JUDGE_PARTIAL: Verdict.HOLD,
        ReasonCode.JUDGE_ORIGIN: Verdict.HOLD,
        ReasonCode.JUDGE_UNAVAILABLE: Verdict.HOLD,
        ReasonCode.TOOL_NOT_GRANTED: Verdict.BLOCK,
        ReasonCode.CALL_TOO_LARGE: Verdict.BLOCK,
        ReasonCode.TOO_MANY_CALLS: Verdict.BLOCK,
        ReasonCode.TASK_UNKNOWN: Verdict.BLOCK,
        ReasonCode.TASK_EXPIRED: Verdict.BLOCK,
        ReasonCode.TASK_REVOKED: Verdict.BLOCK,
        ReasonCode.APPROVAL_GRANTED: Verdict.ALLOW,
        ReasonCode.APPROVAL_DENIED: Verdict.BLOCK,
        ReasonCode.APPROVAL_TIMEOUT: Verdict.BLOCK,
        ReasonCode.CLIENT_GONE: Verdict.BLOCK,
        ReasonCode.STORE_UNAVAILABLE: Verdict.BLOCK,
    }
)


def tool_error_text(reason: ReasonCode, message: str) -> str:
    """The text of the MCP tool error an agent gets for a call that was not forwarded."""
    if VERDICT_OF[reason] is not Verdict.BLOCK:
        raise ValueError(f"{reason} does not block a call")
    return f"{reason}: {message}"
