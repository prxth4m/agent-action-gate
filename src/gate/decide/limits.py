"""How large a call may be. The arguments come from an agent that may be under someone's control."""

import hashlib
from typing import Any

from gate.store.chain import canonical_json

MAX_ARGUMENT_BYTES = 64 * 1024
MAX_VALUES = 200
MAX_DEPTH = 32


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
    values = 0
    level: list[Any] = [arguments]
    for _ in range(MAX_DEPTH + 1):
        below: list[Any] = []
        for item in level:
            if isinstance(item, dict) and item:
                below += item.values()
            elif isinstance(item, list) and item:
                below += item
            else:
                values += 1
        if values + len(below) > MAX_VALUES:
            return False
        if not below:
            return True
        level = below
    return False
