"""JSON Pointer, RFC 6901."""

from collections.abc import Iterator
from typing import Any


def child(path: str, step: str | int) -> str:
    return f"{path}/{str(step).replace('~', '~0').replace('/', '~1')}"


def shown(value: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    """Like `leaves`, but an empty list or object is shown too, because it is sent as well."""
    if isinstance(value, dict | list) and value:
        items = value.items() if isinstance(value, dict) else enumerate(value)
        for step, item in items:
            yield from shown(item, child(path, step))
    elif path:
        yield path, value
