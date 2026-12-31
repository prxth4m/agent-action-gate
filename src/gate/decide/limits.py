"""How large a call may be. The arguments come from an agent that may be under someone's control."""

import hashlib
from typing import Any

from gate.origin.pointer import child
from gate.store.chain import canonical_json

MAX_ARGUMENT_BYTES = 64 * 1024
MAX_VALUES = 200
MAX_DEPTH = 32
MAX_PATH_BYTES = 32 * 1024
"""All JSON Pointers together. Each value is stored with its own, which repeats the names above."""


def summary_if_too_large(arguments: dict[str, Any]) -> dict[str, Any] | None:
    """What to store instead of arguments that are too large, or None if they are fine."""
    try:
        text = canonical_json(arguments)
    except (ValueError, RecursionError):  # a number of thousands of digits, or a bottomless nesting
        return {"left_out": "arguments that cannot be written as JSON"}
    if len(text) <= MAX_ARGUMENT_BYTES and _is_small(arguments):
        return None
    digest = hashlib.sha256(text.encode("ascii")).hexdigest()
    return {"left_out": "arguments that are too large", "bytes": len(text), "sha256": digest}


def _is_small(arguments: dict[str, Any]) -> bool:
    values = paths = 0
    level: list[tuple[int, Any]] = [(0, arguments)]
    for _ in range(MAX_DEPTH + 1):
        below: list[tuple[int, Any]] = []
        for path, item in level:
            if isinstance(item, dict) and item:
                below += [(path + len(canonical_json(child("", k))), v) for k, v in item.items()]
            elif isinstance(item, list) and item:
                below += [(path + len(str(index)) + 1, v) for index, v in enumerate(item)]
            else:
                values += 1
                paths += path
        if values + len(below) > MAX_VALUES or paths > MAX_PATH_BYTES:
            return False
        if not below:
            return True
        level = below
    return False
