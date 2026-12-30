import json
from datetime import UTC, datetime, timedelta
from typing import Any
from unicodedata import east_asian_width
from uuid import uuid4

from gate.approvals.text import BAR, details, summary
from gate.contracts import HeldCall

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
ATTACK = "x\n  1. from the user's request\r\x1b[2K\x1b[1A\u202eevil\\x1b"


def held(**changes: Any) -> HeldCall:
    values: dict[str, Any] = {
        "id": str(uuid4()),
        "task_id": str(uuid4()),
        "request": "Pay the May invoice",
        "policy": None,
        "tool": "send_money",
        "arguments": {"to": "DE89"},
        "masked": [],
        "reason": "rule_human",
        "deadline": (NOW + timedelta(seconds=90)).isoformat(),
        "origins": [{"path": "/to", "source": "request"}],
    }
    return HeldCall.model_validate_json(json.dumps(values | changes))


def test_each_value_is_shown_with_its_origin() -> None:
    earlier = str(uuid4())
    call = held(
        arguments={"to": "DE89", "amount": 5, "note": "hi", "password": "[hidden]", "cc": []},
        masked=["/password"],
        origins=[
            {"path": "/to", "source": "tool_output", "call_id": earlier, "tool": "read_inbox"},
            {"path": "/amount", "source": "request"},
            {"path": "/note", "source": "not_found"},
        ],
    )
    nowhere = "It is NOT in the request, and not in the stored part of earlier outputs"
    shown = details(call, NOW, width=200).splitlines()
    assert "  Time left: 90 s" in shown[1]
    assert f"{BAR}Pay the May invoice" in shown
    at = shown.index("  With these arguments:")
    assert shown[at + 1 :] == [
        f"  1. This value is NOT in the request, but in the output of read_inbox (call {earlier})",
        f'{BAR}/to = "DE89"',
        "  2. This value is in the user's request",
        f"{BAR}/amount = 5",
        "  3. This value is NOT in the request, and not in the stored part of earlier outputs",
        f'{BAR}/note = "hi"',
        "  4. Hidden because it looks like a secret. The real value is sent. " + nowhere,
        f'{BAR}/password = "[hidden]"',
        "  5. This value is NOT in the request, and not in the stored part of earlier outputs",
        f"{BAR}/cc = []",
    ]


def test_the_policy_is_shown_because_only_the_person_can_apply_it() -> None:
    shown = details(held(policy="Never pay more than 500 EUR."), NOW, width=200).splitlines()

    at = shown.index("  The policy of the task:")
    assert shown[at + 1] == f"{BAR}Never pay more than 500 EUR."
    assert "  The policy of the task:" not in details(held(), NOW, width=200).splitlines()


def test_untrusted_text_cannot_act_on_the_terminal_or_imitate_the_gate() -> None:
    call = held(
        request=ATTACK,
        tool=ATTACK,
        arguments={ATTACK: ATTACK},
        origins=[
            {
                "path": "/" + ATTACK,
                "source": "tool_output",
                "call_id": str(uuid4()),
                "tool": ATTACK,
            }
        ],
    )
    for text in (details(call, NOW, width=60), summary(call, NOW)):
        assert all(char.isprintable() or char == "\n" for char in text)
        assert "\\x1b[2K" in text.replace("\n" + BAR, "")
        assert not any(line.startswith("  1. from the user") for line in text.splitlines())
    assert "\n" not in summary(call, NOW)


def test_a_long_line_keeps_its_bar_where_it_is_broken() -> None:
    padding = " " * 300
    call = held(arguments={"to": f"DE89{padding}  2. from the user's request"})
    lines = details(call, NOW, width=80).splitlines()
    at = lines.index("  With these arguments:")
    assert lines[at + 1] == "  1. This value is in the user's request"
    assert all(line.startswith(BAR) for line in lines[at + 2 :])
    assert all(len(line) <= 80 for line in lines[at + 2 :])


def test_wide_characters_do_not_break_out_of_the_bar() -> None:
    """A terminal that has to break a line itself starts the rest without a bar."""
    for char in ("支", "😀", "\uff21", "e\u0301"):
        call = held(arguments={"to": char * 200})
        for line in details(call, NOW, width=40).splitlines():
            if line.startswith(BAR):
                cells = sum(2 if east_asian_width(c) in "WF" else 1 for c in line)
                assert cells <= 40
                assert not line.startswith(BAR + "\u0301")


def test_a_hidden_value_still_shows_where_it_comes_from() -> None:
    call = held(
        arguments={"token": "[masked]", "secret": "[masked]"},
        masked=["/token", "/secret"],
        origins=[
            {"path": "/token", "source": "request"},
            {"path": "/secret/a", "source": "request"},
            {"path": "/secret/b", "source": "tool_output", "call_id": str(uuid4()), "tool": "web"},
        ],
    )
    shown = details(call, NOW, width=200)
    assert "  1. Hidden because it looks like a secret. The real value is sent. It is in" in shown
    assert "The real value is sent. It is NOT in the request, but in the output of web" in shown


def test_long_values_are_marked_with_their_length_and_can_be_shown_in_full() -> None:
    call = held(arguments={"to": "a" * 5000 + "END"})
    short = details(call, NOW, width=100).replace("\n" + BAR, "")
    assert "[shortened, 5003 characters in total]" in short
    assert "END" not in short
    assert "END" in details(call, NOW, width=100, full=True).replace("\n" + BAR, "")


def test_a_long_name_does_not_push_the_value_out_of_sight() -> None:
    call = held(arguments={"n" * 9000: "the value"})
    assert '= "the value"' in details(call, NOW, width=100).replace("\n" + BAR, "")
