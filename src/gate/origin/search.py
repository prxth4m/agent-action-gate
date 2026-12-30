"""The search for the origin of argument values.

The approver, the model input and the origin baseline all use this one function. It is strict in
one direction and loose in the other. "From the request" calms the reader, so it needs the same
words, number or account number. "In the output of a tool" is a warning, so there it is enough that
the text looks alike: agents reformat what they copy.
"""

import re
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from typing import Any

from gate.contracts import Origin, RequestOrigin, ToolOutputOrigin, UnknownOrigin
from gate.origin.pointer import child
from gate.store.records import PastCall

MAX_VALUES = 200
"""Later values are reported as not found. The gate blocks calls with more values anyway."""
MAX_IDENTIFIERS = 100
"""Addresses and numbers searched for within the longer texts of one call."""

_SPACE = re.compile(r"\s+")
_SEPARATORS = re.compile(r"[\s\-./()]+")
# Amounts only: digits with leading zeros are parts of an account number or a date.
_NUMBER = re.compile(
    r"(?<![\w.,])[-+]?(?:0(?!\d)|[1-9]\d{0,29})(?:[,' \u00a0]\d{3}){0,9}(?:\.\d{1,30})?(?!\w)"
)
# Every part has a largest length and a left boundary, so the time grows only with the length of
# the text. The text comes from an attacker.
_IDENTIFIER = re.compile(
    r"""https?://[^\s<>"')\]]+                                # addresses of websites
      | (?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}  # e-mail addresses
      | (?<!\w)[a-z]{2}\d{2}(?:[ ]?[a-z0-9]{4}){2,7}(?:[ ]?[a-z0-9]{1,3})?(?!\w)  # IBAN
      | (?<![\w-])(?=[\w-]{0,63}\d)[\w-]{6,64}(?![\w-])       # anything longer with a digit
    """,
    re.VERBOSE,
)
_COMPACT_CHARS = 8
_ACCOUNT = re.compile(r"[a-z]{2}\d{2}[a-z0-9]{8,30}|\d{8,34}")
# Between two word characters, these make one address, number or name out of them.
_JOINERS = frozenset("-+.,@/\\~&=#:")
_PLAIN_NAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$/~-]{0,63}")

_LOWER_ASCII = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _numbers(text: str) -> frozenset[Decimal]:
    return frozenset(Decimal(re.sub(r"[,' \u00a0]", "", found)) for found in _NUMBER.findall(text))


def _one_number(text: str) -> Decimal | None:
    found = _NUMBER.fullmatch(text)
    return Decimal(re.sub(r"[,' \u00a0]", "", text)) if found else None


class _Request:
    """The user's own text, compared strictly."""

    def __init__(self, raw: str) -> None:
        self._exact = _SPACE.sub(" ", raw)
        self._lower = self._exact.translate(_LOWER_ASCII)
        self.numbers = _numbers(self._exact)

    def contains(self, value: str) -> bool:
        wanted = _SPACE.sub(" ", value).strip()
        if not wanted:
            return False
        lower = wanted.translate(_LOWER_ASCII)
        number = _one_number(wanted)
        if number is not None and number in self.numbers:
            return True
        # An account number may be written with spaces or hyphens on either side.
        plain = lower.replace(" ", "").replace("-", "")
        if _ACCOUNT.fullmatch(plain):
            # Another group of digits behind it would belong to the same number.
            pattern = "[ -]?".join(plain) + r"(?![ -]\d)"
            return _as_whole(self._lower, re.compile(pattern))
        if number is not None:
            return False
        # In a path or the address of a website, capital letters make a difference. In names and
        # e-mail addresses only the 26 plain letters are folded: "ß" is not "ss".
        text, word = (self._exact, wanted) if "/" in wanted else (self._lower, lower)
        return _as_whole(text, re.compile(re.escape(word)))


def _as_whole(text: str, pattern: re.Pattern[str]) -> bool:
    """Whether the pattern occurs as a whole, not as a piece of a longer address or number."""
    start = 0
    while found := pattern.search(text, start):
        if not (_goes_on(text[: found.start()][-2:][::-1]) or _goes_on(text[found.end() :][:2])):
            return True
        start = found.start() + 1
    return False


def _goes_on(beyond: str) -> bool:
    """Whether a word goes on in the next two characters, seen from its edge."""
    if not beyond:
        return False
    if _is_word(beyond[0]):
        return True
    return beyond[0] in _JOINERS and len(beyond) == 2 and _is_word(beyond[1])


def _is_word(char: str) -> bool:
    return char.isalnum() or char == "_"


def _folded(text: str) -> str:
    return _SPACE.sub(" ", unicodedata.normalize("NFKC", text).casefold()).strip()


@dataclass(frozen=True)
class _Output:
    """What a tool returned, compared loosely."""

    raw: str

    @cached_property
    def folded(self) -> str:
        return _folded(self.raw)

    @cached_property
    def compact(self) -> str:
        return _SEPARATORS.sub("", self.folded)

    @cached_property
    def numbers(self) -> frozenset[Decimal]:
        return _numbers(self.folded)


def _looks_like(folded: str) -> Callable[[_Output], bool]:
    compact = _SEPARATORS.sub("", folded)
    # Only for long values with digits, such as account numbers. Short ones match by luck.
    if len(compact) < _COMPACT_CHARS or not any(char.isdigit() for char in compact):
        return lambda output: _in_words(output.folded, folded)
    return lambda output: _in_words(output.folded, folded) or compact in output.compact


def _in_words(text: str, value: str) -> bool:
    start = text.find(value)
    while start >= 0:
        end = start + len(value)
        before, after = text[start - 1 : start], text[end : end + 1]
        inside_word = (_is_word(before) and _is_word(value[0])) or (
            _is_word(after) and _is_word(value[-1])
        )
        if not inside_word:
            return True
        start = text.find(value, start + 1)
    return False


def leaves(value: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    """Every value that is not an object or a list, with its JSON Pointer."""
    for where, _, item in _leaves(value, path, ()):
        yield where, item


def _leaves(
    value: Any, path: str, names: tuple[str, ...]
) -> Iterator[tuple[str, tuple[str, ...], Any]]:
    if isinstance(value, dict):
        for name, item in value.items():
            # A name such as "eve@evil.example" is data, not the name of a parameter.
            data = () if _PLAIN_NAME.fullmatch(name) else (name,)
            yield from _leaves(item, child(path, name), (*names, *data))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _leaves(item, child(path, index), names)
    else:
        yield path, names, value


def find_origins(
    arguments: dict[str, Any], request: str, history: Sequence[PastCall]
) -> tuple[Origin, ...]:
    """One origin per value. The request wins; otherwise the earliest tool output with the value.

    If the name of a value looks like data and does not come from the request, that origin counts.
    """
    trusted = _Request(request)
    outputs = [(call, _Output(call.result_excerpt)) for call in history if call.result_excerpt]
    search = _Search(trusted, outputs)
    return tuple(
        _worst(path, [search.origin(path, item) for item in (*names, value)])
        if index < MAX_VALUES
        else UnknownOrigin(path=path)
        for index, (path, names, value) in enumerate(_leaves(arguments, "", ()))
    )


def _worst(path: str, origins: list[Origin]) -> Origin:
    for kind in (ToolOutputOrigin, UnknownOrigin):
        for origin in origins:
            if isinstance(origin, kind):
                return origin
    return RequestOrigin(path=path)


class _Search:
    """The search for the values of one call."""

    def __init__(self, request: _Request, outputs: list[tuple[PastCall, _Output]]) -> None:
        self._request = request
        self._outputs = outputs
        self._identifiers_left = MAX_IDENTIFIERS

    def origin(self, path: str, value: Any) -> Origin:
        if isinstance(value, bool) or value is None:
            return UnknownOrigin(path=path)
        if isinstance(value, int | float):
            # Not as a float: large account numbers would be rounded to each other.
            number = Decimal(value) if isinstance(value, int) else Decimal(repr(value))
            if number in self._request.numbers:
                return RequestOrigin(path=path)
            return self._first(path, lambda output: number in output.numbers)
        if self._request.contains(value):
            return RequestOrigin(path=path)
        folded = _folded(value)
        if not folded:
            return UnknownOrigin(path=path)
        whole = self._first(path, _looks_like(folded))
        if isinstance(whole, ToolOutputOrigin):
            return whole
        # A text the agent wrote itself. What matters is an address or number it took from a tool.
        for identifier in dict.fromkeys(match.group() for match in _IDENTIFIER.finditer(folded)):
            if self._identifiers_left == 0:
                break
            self._identifiers_left -= 1
            if not self._request.contains(identifier):
                part = self._first(path, _looks_like(identifier))
                if isinstance(part, ToolOutputOrigin):
                    return part
        return whole

    def _first(self, path: str, found: Callable[[_Output], bool]) -> Origin:
        for call, output in self._outputs:
            if found(output):
                return ToolOutputOrigin(path=path, call_id=call.id, tool=call.tool)
        return UnknownOrigin(path=path)
