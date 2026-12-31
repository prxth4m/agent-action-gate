import json

import pytest

from gate.contracts import (
    STATUS_OF,
    VERDICT_OF,
    ErrorBody,
    ErrorCode,
    ErrorDetail,
    ReasonCode,
    Verdict,
    tool_error_text,
)


def test_every_reason_leads_to_the_verdict_in_the_design() -> None:
    # Written out by hand on purpose: these strings are stored in the log for good.
    assert dict(VERDICT_OF) == {
        "rule_auto": "allow",
        "rule_human": "hold",
        "judge_allow": "allow",
        "judge_hold": "hold",
        "judge_block": "block",
        "judge_partial": "hold",
        "judge_origin": "hold",
        "judge_unavailable": "hold",
        "tool_not_granted": "block",
        "call_too_large": "block",
        "too_many_calls": "block",
        "task_unknown": "block",
        "task_expired": "block",
        "task_revoked": "block",
        "approval_granted": "allow",
        "approval_denied": "block",
        "approval_timeout": "block",
        "client_gone": "block",
        "store_unavailable": "block",
    }


def test_no_code_is_left_without_a_verdict_or_a_status() -> None:
    assert set(VERDICT_OF) == set(ReasonCode)
    assert set(STATUS_OF) == set(ErrorCode)


def test_every_error_code_has_the_status_in_the_design() -> None:
    assert dict(STATUS_OF) == {
        "unauthorized": 401,
        "forbidden": 403,
        "not_found": 404,
        "method_not_allowed": 405,
        "already_answered": 409,
        "approval_closed": 410,
        "invalid_request": 422,
        "internal_error": 500,
        "store_unavailable": 503,
    }


def test_the_error_body_has_the_documented_shape() -> None:
    body = ErrorBody(error=ErrorDetail(code=ErrorCode.FORBIDDEN, message="Not your key."))
    assert json.loads(body.model_dump_json()) == {
        "error": {"code": "forbidden", "message": "Not your key."}
    }


@pytest.mark.parametrize("reason", ReasonCode)
def test_only_a_blocked_call_becomes_a_tool_error(reason: ReasonCode) -> None:
    if VERDICT_OF[reason] is Verdict.BLOCK:
        assert tool_error_text(reason, "Stopped.") == f"{reason.value}: Stopped."
    else:
        with pytest.raises(ValueError, match="does not block"):
            tool_error_text(reason, "Stopped.")
