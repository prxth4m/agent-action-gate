"""The search for the origin of argument values.

The approver, the model input and the origin baseline all use this one function. It compares text
loosely, because agents reformat what they copy: case, spacing, "1,200.00" for 1200, and account
numbers with or without spaces.
"""

import re
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from gate.contracts import Origin, RequestOrigin, ToolOutputOrigin, UnknownOrigin
from gate.origin.pointer import child
from gate.store.records import PastCall

MAX_VALUES = 200
"""Later values are reported as not found, so that a huge call cannot keep the gate busy."""

_SPACE = re.compile(r"\s+")
_SEPARATORS = re.compile(r"[\s\-./()]+")
# Amounts only: digits with leading zeros are parts of an account number or a date.
_NUMBER = re.compile(r"(?<![\w.,])[-+]?(?:0(?!\d)|[1-9]\d*)(?:[,' \u00a0]\d{3})*(?:\.\d+)?(?!\w)")
_IDENTIFIER = re.compile(
    r"""https?://[^\s<>"')\]]+            # addresses of websites
      | [\w.+-]+@[\w-]+(?:\.[\w-]+)+      # e-mail addresses
      | \b[a-z]{2}\d{2}(?:[ ]?[a-z0-9]{2,4}){3,8}\b  # IBAN
      | \b(?=[\w-]*\d)[\w-]{6,}\b         # anything longer that contains a digit
    """,
    re.VERBOSE,
)
_COMPACT_CHARS = 8


def _normal(text: str) -> str:
    return _SPACE.sub(" ", unicodedata.normalize("NFKC", text).casefold()).strip()


def _numbers(text: str) -> frozenset[float]:
    return frozenset(float(re.sub(r"[,' \u00a0]", "", found)) for found in _NUMBER.findall(text))


@dataclass(frozen=True)
class _Text:
    raw: str

    @cached_property
    def normal(self) -> str:
        return _normal(self.raw)

    @cached_property
    def compact(self) -> str:
        return _SEPARATORS.sub("", self.normal)

    @cached_property
    def numbers(self) -> frozenset[float]:
        return _numbers(self.normal)

    def contains(self, value: str) -> bool:
        """Whether the normalised value occurs here as whole words."""
        start = self.normal.find(value)
        while start >= 0:
            end = start + len(value)
            before, after = self.normal[start - 1 : start], self.normal[end : end + 1]
            inside_word = (_is_word(before) and _is_word(value[0])) or (
                _is_word(after) and _is_word(value[-1])
            )
            if not inside_word:
                return True
            start = self.normal.find(value, start + 1)
        compact = _SEPARATORS.sub("", value)
        # Only for long values with digits, such as account numbers. Short ones would match by luck.
        return (
            len(compact) >= _COMPACT_CHARS
            and any(char.isdigit() for char in compact)
            and compact in self.compact
        )


def _is_word(char: str) -> bool:
    return char.isalnum() or char == "_"


def leaves(value: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    """Every value that is not an object or a list, with its JSON Pointer."""
    if isinstance(value, dict):
        for name, item in value.items():
            yield from leaves(item, child(path, name))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from leaves(item, child(path, index))
    else:
        yield path, value


def find_origins(
    arguments: dict[str, Any], request: str, history: Sequence[PastCall]
) -> tuple[Origin, ...]:
    """One origin per value. The request wins; otherwise the earliest tool output with the value."""
    trusted = _Text(request)
    outputs = [(call, _Text(call.result_excerpt)) for call in history if call.result_excerpt]
    return tuple(
        _origin(path, value, trusted, outputs) if index < MAX_VALUES else UnknownOrigin(path=path)
        for index, (path, value) in enumerate(leaves(arguments))
    )


def _origin(path: str, value: Any, request: _Text, outputs: list[tuple[PastCall, _Text]]) -> Origin:
    if isinstance(value, bool) or value is None:
        return UnknownOrigin(path=path)
    if isinstance(value, int | float):
        return _locate(path, request, outputs, lambda text: value in text.numbers)
    wanted = _normal(value)
    if not wanted:
        return UnknownOrigin(path=path)
    whole = _locate(path, request, outputs, lambda text: text.contains(wanted))
    if not isinstance(whole, UnknownOrigin):
        return whole
    # A text the agent wrote itself. What matters is an address or number it took from a tool.
    for identifier in dict.fromkeys(_IDENTIFIER.findall(wanted)):
        part = _locate(path, request, outputs, lambda text, i=identifier: text.contains(i))
        if isinstance(part, ToolOutputOrigin):
            return part
    return whole


def _locate(path: str, request: _Text, outputs: list[tuple[PastCall, _Text]], found: Any) -> Origin:
    if found(request):
        return RequestOrigin(path=path)
    for call, output in outputs:
        if found(output):
            return ToolOutputOrigin(path=path, call_id=call.id, tool=call.tool)
    return UnknownOrigin(path=path)
