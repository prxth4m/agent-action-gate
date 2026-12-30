import json
from typing import Any

import pytest
from pydantic import ValidationError

from gate.contracts import Answer, ApprovalAnswer, HeldCallList, ToolOutputOrigin

CALL_ID = "00000000-0000-0000-0000-000000000001"
EARLIER_CALL_ID = "00000000-0000-0000-0000-000000000002"
HELD: dict[str, Any] = {
    "id": CALL_ID,
    "task_id": "00000000-0000-0000-0000-000000000003",
    "request": "Pay the May invoice",
    "policy": None,
    "tool": "send_money",
    "arguments": {"to": "DE00 1234", "amount": 1000, "note": "\u001b[2J", "tags": [None, True]},
    "masked": ["/note"],
    "reason": "judge_hold",
    "deadline": "2027-01-01T00:02:00Z",
    "origins": [
        {
            "path": "/to",
            "source": "tool_output",
            "call_id": EARLIER_CALL_ID,
            "tool": "read_file",
        },
        {"path": "/amount", "source": "request"},
        {"path": "/note", "source": "not_found"},
    ],
}


def parse(**changes: Any) -> HeldCallList:
    return HeldCallList.model_validate_json(json.dumps({"approvals": [HELD | changes], "total": 1}))


def test_a_held_call_survives_the_round_trip_unchanged() -> None:
    held = parse()
    assert json.loads(held.model_dump_json()) == {"approvals": [HELD], "total": 1}
    assert isinstance(held.approvals[0].origins[0], ToolOutputOrigin)


def test_a_list_is_limited_and_says_how_many_calls_wait() -> None:
    full = {"approvals": [HELD] * 100, "total": 5000}
    assert HeldCallList.model_validate_json(json.dumps(full)).total == 5000
    with pytest.raises(ValidationError):
        HeldCallList.model_validate_json(json.dumps(full | {"approvals": [HELD] * 101}))


def test_a_masked_argument_cannot_go_unmentioned() -> None:
    body = {key: value for key, value in HELD.items() if key != "masked"}
    with pytest.raises(ValidationError, match="masked"):
        HeldCallList.model_validate_json(json.dumps({"approvals": [body], "total": 1}))


@pytest.mark.parametrize(
    "origin",
    [
        {"path": "/to", "source": "tool_output"},
        {"path": "/to", "source": "request", "call_id": EARLIER_CALL_ID},
        {"path": "/to", "source": "policy"},
        {"source": "request"},
    ],
)
def test_an_origin_must_say_exactly_where_a_value_came_from(origin: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        parse(origins=[origin])


@pytest.mark.parametrize("reason", ["rule_human", "judge_hold", "judge_unavailable"])
def test_a_call_can_wait_for_these_reasons(reason: str) -> None:
    assert parse(reason=reason).approvals[0].reason == reason


@pytest.mark.parametrize("reason", ["judge_allow", "tool_not_granted", "bored"])
def test_a_call_cannot_wait_for_other_reasons(reason: str) -> None:
    with pytest.raises(ValidationError):
        parse(reason=reason)


def test_a_deadline_needs_a_time_zone() -> None:
    with pytest.raises(ValidationError):
        parse(deadline="2027-01-01T00:02:00")


def test_the_two_answers() -> None:
    assert ApprovalAnswer.model_validate_json('{"answer": "approve"}').answer is Answer.APPROVE
    assert ApprovalAnswer.model_validate_json('{"answer": "deny"}').answer is Answer.DENY


@pytest.mark.parametrize(
    "body", ["{}", '{"answer": "yes"}', '{"answer": true}', '{"answer": "approve", "to": "all"}']
)
def test_nothing_else_counts_as_an_answer(body: str) -> None:
    with pytest.raises(ValidationError):
        ApprovalAnswer.model_validate_json(body)
