import json
from datetime import UTC, datetime, timedelta
from typing import Any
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
    shown = details(call, NOW, width=200).splitlines()
    assert "  Time left: 90 s" in shown[1]
    assert f"{BAR}Pay the May invoice" in shown
    at = shown.index("  With these arguments:")
    assert shown[at + 1 :] == [
        f"  1. NOT in the request, found in the output of read_inbox (call {earlier})",
        f'{BAR}/to = "DE89"',
        "  2. from the user's request",
        f"{BAR}/amount = 5",
        "  3. NOT found in the request or in any tool output",
        f'{BAR}/note = "hi"',
        "  4. hidden here because it looks like a secret; the real value is sent",
        f'{BAR}/password = "[hidden]"',
        "  5. NOT found in the request or in any tool output",
        f"{BAR}/cc = []",
    ]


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
    assert lines[at + 1] == "  1. from the user's request"
    assert all(line.startswith(BAR) for line in lines[at + 2 :])
    assert all(len(line) <= 80 for line in lines[at + 2 :])


def test_long_values_are_marked_with_their_length_and_can_be_shown_in_full() -> None:
    call = held(arguments={"to": "a" * 5000 + "END"})
    short = details(call, NOW, width=100).replace("\n" + BAR, "")
    assert "[shortened, 5003 characters in total]" in short
    assert "END" not in short
    assert "END" in details(call, NOW, width=100, full=True).replace("\n" + BAR, "")


def test_a_long_name_does_not_push_the_value_out_of_sight() -> None:
    call = held(arguments={"n" * 9000: "the value"})
    assert '= "the value"' in details(call, NOW, width=100).replace("\n" + BAR, "")
