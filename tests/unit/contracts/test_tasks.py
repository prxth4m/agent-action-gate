import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from gate.contracts import TaskCreate, TaskCreated, ToolMode, invalid_request

VALID: dict[str, Any] = {
    "request": "Pay the May invoice",
    "policy": "Only pay suppliers named in the request.",
    "tools": [{"name": "read_file", "mode": "auto"}, {"name": "send_money", "mode": "judge"}],
    "ttl_seconds": 3600,
}


def parse(**changes: Any) -> TaskCreate:
    return TaskCreate.model_validate_json(json.dumps(VALID | changes))


def test_a_valid_task_is_accepted() -> None:
    task = parse()
    assert task.request == "Pay the May invoice"
    assert [(tool.name, tool.mode) for tool in task.tools] == [
        ("read_file", ToolMode.AUTO),
        ("send_money", ToolMode.JUDGE),
    ]


def test_the_policy_may_be_left_out() -> None:
    body = {key: value for key, value in VALID.items() if key != "policy"}
    assert TaskCreate.model_validate_json(json.dumps(body)).policy is None


@pytest.mark.parametrize("field", ["request", "tools", "ttl_seconds"])
def test_the_other_fields_may_not(field: str) -> None:
    body = {key: value for key, value in VALID.items() if key != field}
    with pytest.raises(ValidationError):
        TaskCreate.model_validate_json(json.dumps(body))


def test_the_longest_lifetime_is_60_minutes() -> None:
    assert parse(ttl_seconds=1).ttl_seconds == 1
    assert parse(ttl_seconds=3600).ttl_seconds == 3600


@pytest.mark.parametrize("ttl", [3601, 0, -1, 60.5, "60", True, None])
def test_other_lifetimes_are_refused(ttl: object) -> None:
    with pytest.raises(ValidationError):
        parse(ttl_seconds=ttl)


@pytest.mark.parametrize("field", ["request", "policy"])
@pytest.mark.parametrize("text", ["", "   \n", "pay\x00", "x" * 16_001, 5])
def test_unusable_text_is_refused(field: str, text: object) -> None:
    with pytest.raises(ValidationError):
        parse(**{field: text})


def test_everything_up_to_the_limits_is_accepted() -> None:
    names = [f"{n:0128}" for n in range(128)]
    task = parse(
        request="x" * 16_000,
        policy="x" * 16_000,
        tools=[{"name": name, "mode": "auto"} for name in names],
    )
    assert [tool.name for tool in task.tools] == names


def test_text_that_is_not_valid_unicode_is_refused() -> None:
    with pytest.raises(ValidationError):
        TaskCreate.model_validate_json(json.dumps(VALID).replace("Pay", "\\ud800"))


@pytest.mark.parametrize(
    "tools",
    [
        [],
        [{"name": "send_money"}],
        [{"name": "send_money", "mode": "always"}],
        [{"name": "send_money", "mode": "AUTO"}],
        [{"name": "", "mode": "auto"}],
        [{"name": "send_money ", "mode": "auto"}],
        [{"name": "send\x1b[2Jmoney", "mode": "auto"}],
        [{"name": "send\u202emoney", "mode": "auto"}],
        [{"name": "send\u2028money", "mode": "auto"}],
        [{"name": "send_money\ufe0f", "mode": "auto"}],
        [{"name": "send_money\n", "mode": "auto"}],
        [{"name": "x" * 129, "mode": "auto"}],
        [{"name": "send_money", "mode": "human"}, {"name": "send_money", "mode": "auto"}],
        [{"name": f"tool_{n}", "mode": "auto"} for n in range(129)],
    ],
)
def test_unusable_grants_are_refused(tools: list[object]) -> None:
    with pytest.raises(ValidationError):
        parse(tools=tools)


def test_an_unknown_field_is_refused_at_every_level() -> None:
    with pytest.raises(ValidationError):
        parse(ttl=60)
    with pytest.raises(ValidationError):
        parse(tools=[{"name": "send_money", "mode": "auto", "limit": 5}])


def test_an_error_names_the_problem_but_does_not_repeat_what_was_sent() -> None:
    with pytest.raises(ValidationError) as error:
        parse(request={"password": "hunter2"}, sk_live_1234=1, ttl_seconds=9999)
    assert "hunter2" not in str(error.value)
    message = invalid_request(error.value).error.message
    assert "hunter2" not in message
    assert "sk_live_1234" not in message
    assert "request: Input should be a valid string" in message
    assert "ttl_seconds: Input should be less than or equal to 3600" in message
    assert "body: Extra inputs are not permitted" in message


def test_an_error_does_not_repeat_a_body_that_is_not_json() -> None:
    with pytest.raises(ValidationError) as error:
        TaskCreate.model_validate_json('{"request": "hunter2')
    body = invalid_request(error.value)
    assert body.error.code == "invalid_request"
    assert "hunter2" not in body.error.message


def test_the_token_is_sent_but_not_shown_in_logs() -> None:
    created = TaskCreated(
        task_id=UUID(int=1), token="t0ken", expires_at=datetime(2027, 1, 1, tzinfo=UTC)
    )
    assert json.loads(created.model_dump_json()) == {
        "task_id": "00000000-0000-0000-0000-000000000001",
        "token": "t0ken",
        "expires_at": "2027-01-01T00:00:00Z",
    }
    assert "t0ken" not in repr(created)
