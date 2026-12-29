"""How a held call looks in a terminal. Everything in it may come from an attacker.

Untrusted text never shares a line with the gate's own words, except for short names. Each of its
lines starts with a bar, also where a long line is broken, so it cannot imitate the gate.
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from gate.contracts import HeldCall, Origin, RequestOrigin, ToolOutputOrigin
from gate.display import visible
from gate.origin.pointer import child

VALUE_LIMIT = 2000
NAME_LIMIT = 100
BAR = "    | "


def summary(call: HeldCall, now: datetime) -> str:
    return f"{call.id}  {_seconds_left(call, now):>3} s left  {visible(call.tool, NAME_LIMIT)}"


def details(call: HeldCall, now: datetime, *, width: int, full: bool = False) -> str:
    limit = None if full else VALUE_LIMIT

    def block(text: str) -> list[str]:
        return _barred(visible(text, limit), width)

    lines = [
        f"Held call {call.id}",
        f"  Time left: {_seconds_left(call, now)} s (until {call.deadline.astimezone():%H:%M:%S})",
        f"  Held because: {call.reason}",
        "  The user asked for:",
        *block(call.request),
        "  The agent wants to call the tool:",
        *block(call.tool),
        "  With these arguments:" if call.arguments else "  Without arguments.",
    ]
    origins = {origin.path: origin for origin in call.origins}
    for number, (path, value) in enumerate(_values(call.arguments), 1):
        if path in call.masked:
            source = "hidden here because it looks like a secret; the real value is sent"
        else:
            source = _source(origins.get(path))
        # Shortened one by one, so that a long name cannot push the value out of sight.
        shown = f"{visible(path, limit)} = {_literal(value, limit)}"
        lines += [f"  {number}. {source}", *_barred(shown, width)]
    return "\n".join(lines)


def _values(value: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    """Like `leaves`, but an empty list or object is shown too, because it is sent as well."""
    if isinstance(value, dict | list) and value:
        items = value.items() if isinstance(value, dict) else enumerate(value)
        for step, item in items:
            yield from _values(item, child(path, step))
    elif path:
        yield path, value


def _literal(value: Any, limit: int | None) -> str:
    # Text is put in quotes by hand: json.dumps would add a second layer of escapes.
    if isinstance(value, str):
        return f'"{visible(value, limit)}"'
    return visible(json.dumps(value), limit)


def _source(origin: Origin | None) -> str:
    match origin:
        case RequestOrigin():
            return "from the user's request"
        case ToolOutputOrigin():
            tool = visible(origin.tool, NAME_LIMIT)
            return f"NOT in the request, found in the output of {tool} (call {origin.call_id})"
        case _:
            return "NOT found in the request or in any tool output"


def _barred(text: str, width: int) -> list[str]:
    room = max(width - len(BAR), 20)
    return [BAR + text[start : start + room] for start in range(0, len(text) or 1, room)]


def _seconds_left(call: HeldCall, now: datetime) -> int:
    return max(0, int((call.deadline - now.astimezone(UTC)).total_seconds()))
