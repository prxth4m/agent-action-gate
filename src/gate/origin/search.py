"""The search for the origin of argument values.

The approver, the model input and the origin baseline all use this one function. It is strict in
one direction and loose in the other. "From the request" calms the reader, so it needs the same
words, number or account number. "In the output of a tool" is a warning, so there it is enough that
the text looks alike: agents reformat what they copy.
"""

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterator, Sequence
from decimal import Decimal
from functools import cached_property, lru_cache
from itertools import accumulate, chain, islice
from typing import Any

from gate.contracts import Origin, RequestOrigin, ToolOutputOrigin, UnknownOrigin
from gate.origin.pointer import child
from gate.store.records import PastCall

MAX_VALUES = 200
"""Later values are reported as not found. The gate blocks calls with more values anyway."""
MAX_IDENTIFIERS = 100
"""Addresses and numbers searched for within the longer texts of one call."""
MAX_LOOKS = 1000
"""Places looked at for one value that turn out to be in the middle of a word."""
MAX_NAME_DIGITS = 3
MAX_FOLDED = 16_000
_PIECE = 1000

_SPACE = re.compile(r"\s+")
_ONE_SPACE = re.compile(r"\s")
_SEPARATORS = re.compile(r"[\s\-./()]+")
# Amounts only: digits with leading zeros are parts of an account number or a date.
_NUMBER = re.compile(
    r"(?<![\w.,])[-+]?(?:[1-9]\d{0,2}(?:[,' \u00a0\u202f]\d{3}){1,9}|0(?!\d)|[1-9]\d{0,29})"
    r"(?:\.\d{1,30})?(?!\w)"
)
_GROUP_MARKS = re.compile(r"[,' \u00a0\u202f]")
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
# Addresses without "https://". They are looked for as well, not instead: "invoice-2024.pdf" is one
# of these, but the output may only say "invoice-2024". The first part of "bob.smith@x.example" is
# none.
_HOST = re.compile(
    r"""(?<![\w.@/+-])(?:[\w-]{1,63}\.){1,8}[a-z]{2,63}(?![\w-]|[\w.+-]{0,64}@)(?:/[^\s<>"')\]]*)?"""
)
_SENTENCE_MARKS = ".,;:!?"
# Characters that nobody sees. In an output they could keep a value from being found.
_INVISIBLE = re.compile(
    "[\u00ad\u034f\u061c\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufe00-\ufe0f\ufeff"
    "\U000e0000-\U000e0fff]"
)
_COMPACT_CHARS = 8
_ACCOUNT = re.compile(r"[a-z]{2}\d{2}[a-z0-9]{8,30}|\d{8,34}")
# Between two word characters, these make one address, number or name out of them.
_JOINERS = frozenset("-+.,@/\\~&=#:'?%!*$;^`{|}\u2019")
# As people write them: in one piece, or in groups of four.
_WRITTEN_ACCOUNT = re.compile(
    r"(?<!\w)(?:[a-z]{2}\d{2}(?:[a-z0-9]{8,30}|(?:(?:-| {1,3})[a-z0-9]{4}){2,7}(?:(?:-| {1,3})[a-z0-9]{1,3})?)"
    r"|\d{4}(?:(?: ?- ?\d{4}){1,8}|(?: {1,3}\d{4}){2,8})(?:[ -]\d{1,3})?)(?!\w)"
)
_DIGIT = re.compile(r"\d")
_END = "\0"
_PLAIN_NAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$/~-]{0,63}")

_LOWER_ASCII = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _number(text: str) -> Decimal:
    return Decimal(_GROUP_MARKS.sub("", text))


def _one_number(text: str) -> Decimal | None:
    found = _NUMBER.fullmatch(text)
    return _number(text) if found else None


class _Request:
    """The user's own text, compared strictly."""

    def __init__(self, raw: str) -> None:
        self._exact = _SPACE.sub(" ", raw)
        self._lower = self._exact.translate(_LOWER_ASCII)
        self._accounts = [found.span() for found in _WRITTEN_ACCOUNT.finditer(self._lower)]
        self.numbers = frozenset(self._amounts(raw))

    def _amounts(self, raw: str) -> Iterator[Decimal]:
        same_length = _ONE_SPACE.sub(" ", raw).translate(_LOWER_ASCII)
        accounts = [found.span() for found in _WRITTEN_ACCOUNT.finditer(same_length)]
        for found in _NUMBER.finditer(raw):
            start, end = found.span()
            # Not the parts of a date, of an invoice number or of an account number. And "invoice
            # 104 500 euros" can mean two things, so it counts as neither.
            if (
                " " not in found.group()
                and not _in_the_middle(raw, start, end)
                and not any(first < end and start < last for first, last in accounts)
            ):
                yield _number(found.group())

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
        if _ACCOUNT.fullmatch(plain) and not lower.startswith("-"):
            # Another group of digits beside it would belong to the same number.
            before = r"(?<!\d[ -])" if plain[0].isdigit() else ""
            account = re.compile(before + "[ -]?".join(plain) + r"(?![ -]\d)")
            return any(
                not _in_the_middle(self._lower, *found.span())
                and self._is_whole(*found.span())
                # "Invoice 10475 500 euros" does not name the account 10475500.
                and (
                    not plain.isdigit() or found.group().isdigit() or found.span() in self._accounts
                )
                for found in islice(account.finditer(self._lower), MAX_LOOKS)
            )
        if number is not None:
            return False
        # In a path or the address of a website, capital letters make a difference. In names and
        # e-mail addresses only the 26 plain letters are folded: "ß" is not "ss".
        text, word = (self._exact, wanted) if "/" in wanted else (self._lower, lower)
        start = text.find(word)
        for _ in range(MAX_LOOKS):
            if start < 0:
                return False
            end = start + len(word)
            if not _in_the_middle(text, start, end) and self._is_whole(start, end):
                return True
            start = text.find(word, start + 1)
        return False

    def _is_whole(self, start: int, end: int) -> bool:
        """Whether an account number in the request is not just a part of a longer one."""
        return not any(
            first < end
            and start < last
            and (first < start or _DIGIT.search(self._lower, end, last))
            for first, last in self._accounts
        )


def _in_the_middle(text: str, start: int, end: int) -> bool:
    """Whether this piece is only a part of a longer address, name or number."""
    before = text[max(start - 8, 0) : start]
    goes_on_before = not before.endswith("://") and _goes_on(before[::-1])
    return goes_on_before or _goes_on(text[end : end + 8])


def _goes_on(beyond: str) -> bool:
    """Whether a word goes on in the next characters, seen from its edge."""
    for char in beyond:
        if _is_word(char):
            return True
        if char not in _JOINERS:
            return False
    return False


def _is_word(char: str) -> bool:
    return char != "" and (char.isalnum() or char == "_" or unicodedata.combining(char) > 0)


def _folded(text: str) -> str:
    return _SPACE.sub(" ", _seen(text)).strip()


def _seen(text: str) -> str:
    """A text without what no reader notices: other forms of a letter, and invisible characters."""
    return unicodedata.normalize("NFKC", _INVISIBLE.sub("", text)).casefold()


def _identifiers(folded: str) -> Iterator[str]:
    """The addresses and numbers in a longer text, each once."""
    found = chain(_IDENTIFIER.finditer(folded), _HOST.finditer(folded))
    # "Open https://example.com/login." The full stop belongs to the sentence.
    each = dict.fromkeys(match.group().rstrip(_SENTENCE_MARKS) for match in found)
    # "Links look like https://..." names no address.
    yield from (text for text in each if text not in ("http://", "https://"))


@lru_cache(maxsize=500)  # at most about 64 MB
def _prepared(output: str) -> tuple[str, str, bool]:
    """An output as it is compared, with and without separators, and whether that is all of it.

    Each call of a task needs all outputs, so the results are kept.
    """
    folded, whole = "", True
    for start in range(0, len(output), _PIECE):
        # Some single characters become eighteen, so the length is limited again.
        if len(folded) >= MAX_FOLDED:
            whole = False
            break
        folded += _seen(output[start : start + _PIECE])
    whole = whole and len(folded) <= MAX_FOLDED
    folded = _SPACE.sub(" ", folded[:MAX_FOLDED].replace(_END, " ")).strip()
    return folded, _SEPARATORS.sub("", folded), whole


class _Outputs:
    """What the tools returned, compared loosely.

    All outputs are joined and searched at once: Python's search takes linear time for a long text,
    but not for many short ones that were made to be slow.
    """

    def __init__(self, history: Sequence[PastCall]) -> None:
        self._calls = [call for call in history if call.result_excerpt]

    @cached_property
    def _folded(self) -> list[str]:
        return [_prepared(call.result_excerpt or "")[0] for call in self._calls]

    @cached_property
    def _words(self) -> "_Joined":
        return _Joined(self._folded)

    @cached_property
    def _compact(self) -> "_Joined":
        return _Joined([_prepared(call.result_excerpt or "")[1] for call in self._calls])

    @cached_property
    def _by_number(self) -> dict[Decimal, PastCall]:
        first: dict[str, PastCall] = {}
        for call, text in zip(self._calls, self._folded, strict=True):
            for number in _NUMBER.findall(text):
                first.setdefault(number, call)
        # Backwards, so that of two ways to write one number the earlier one stays.
        return {_number(text): call for text, call in reversed(first.items())}

    def with_number(self, number: Decimal) -> PastCall | None:
        return self._by_number.get(number)

    def with_text(self, folded: str) -> PastCall | None:
        """The earliest output with this text, or with the same long number in another form."""
        if _END in folded:
            return None
        compact = _SEPARATORS.sub("", folded)
        # Only for long values with digits, such as account numbers. Short ones match by luck.
        if len(compact) >= _COMPACT_CHARS and any(char.isdigit() for char in compact):
            place = self._compact.find(compact)
        else:
            place = self._words.find_word(folded)
        return None if place is None else self._calls[place]


class _Joined:
    def __init__(self, texts: list[str]) -> None:
        self._text = _END.join(texts)
        self._starts = [0, *accumulate(len(text) + 1 for text in texts)]

    def find(self, value: str) -> int | None:
        """The number of the first text that contains a value."""
        return self._number(self._text.find(value))

    def find_word(self, value: str) -> int | None:
        """The same, but not in the middle of a word."""
        text, at = self._text, self._text.find(value)
        for _ in range(MAX_LOOKS):
            if at < 0:
                return None
            end = at + len(value)
            before, after = text[max(at - 1, 0) : at], text[end : end + 1]
            if not (_is_word(before) and _is_word(value[0])) and not (
                _is_word(after) and _is_word(value[-1])
            ):
                break
            at = text.find(value, at + 1)
        # After so many looks, the middle of a word has to do. This side only warns.
        return self._number(at)

    def _number(self, at: int) -> int | None:
        return bisect_right(self._starts, at) - 1 if at >= 0 else None


def leaves(value: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    """Every value that is not an object or a list, with its JSON Pointer."""
    for where, _, item in _leaves(value, path, ()):
        if not isinstance(item, dict | list):
            yield where, item


def _leaves(
    value: Any, path: str, names: tuple[str, ...]
) -> Iterator[tuple[str, tuple[str, ...], Any]]:
    """The same with the names above a value that are data. An empty object can have one, too."""
    if names and value in ({}, []):
        yield path, names, value
    elif isinstance(value, dict):
        for name, item in value.items():
            data = () if _is_plain_name(name) else (name,)
            yield from _leaves(item, child(path, name), (*names, *data))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _leaves(item, child(path, index), names)
    else:
        yield path, names, value


def _is_plain_name(name: str) -> bool:
    """Whether this can be the name of a parameter. "eve@evil.example" and an IBAN are data."""
    return bool(_PLAIN_NAME.fullmatch(name)) and sum(map(str.isdigit, name)) <= MAX_NAME_DIGITS


def find_origins(
    arguments: dict[str, Any], request: str, history: Sequence[PastCall]
) -> tuple[Origin, ...]:
    """One origin per value. The request wins; otherwise the earliest tool output with the value.

    If the name of a value looks like data and does not come from the request, that origin counts.
    """
    search = _Search(_Request(request), _Outputs(history))
    return tuple(
        _worst(
            path, [search.origin(path, item) for item in (*names, value) if item not in ({}, [])]
        )
        if index < MAX_VALUES
        else UnknownOrigin(path=path)
        for index, (path, names, value) in enumerate(_leaves(arguments, "", ()))
    )


def may_come_from_outputs(
    arguments: dict[str, Any], origins: Sequence[Origin], history: Sequence[PastCall]
) -> bool:
    """Whether the call uses a value that a tool's output gave and the user did not.

    That is how an injected instruction reaches a call. The text of an attack can mislead a model,
    but it cannot change where a value stands. If the search did not see all text of all outputs, a
    value found nowhere may stand in the rest: an attacker chooses where in a text to put it.
    """
    if any(isinstance(origin, ToolOutputOrigin) for origin in origins):
        return True
    unknown = {origin.path for origin in origins if isinstance(origin, UnknownOrigin)}
    says_something = any(
        path in unknown and (names or not (value is None or isinstance(value, bool) or value == ""))
        for path, names, value in _leaves(arguments, "", ())
    )
    return says_something and not all(
        call.whole and _prepared(call.result_excerpt or "")[2] for call in history
    )


def _worst(path: str, origins: list[Origin]) -> Origin:
    for kind in (ToolOutputOrigin, UnknownOrigin):
        for origin in origins:
            if isinstance(origin, kind):
                return origin
    return RequestOrigin(path=path)


class _Search:
    """The search for the values of one call."""

    def __init__(self, request: _Request, outputs: _Outputs) -> None:
        self._request = request
        self._outputs = outputs
        self._identifiers_left = MAX_IDENTIFIERS
        self._known: dict[tuple[type, Any], Origin] = {}

    def origin(self, path: str, value: Any) -> Origin:
        key = (type(value), value)
        if key not in self._known:
            self._known[key] = self._find(value)
        return self._known[key].model_copy(update={"path": path})

    def _find(self, value: Any) -> Origin:
        if isinstance(value, bool) or value is None:
            return _origin(None)
        if isinstance(value, int | float):
            # Not as a float: large account numbers would be rounded to each other.
            number = Decimal(value) if isinstance(value, int) else Decimal(repr(value))
            if number in self._request.numbers:
                return RequestOrigin(path="")
            call = self._outputs.with_number(number)
            if call is None and isinstance(value, int) and value >= 10 ** (_COMPACT_CHARS - 1):
                call = self._outputs.with_text(str(value))  # "1234 5678" there, 12345678 here
            return _origin(call)
        if self._request.contains(value):
            return RequestOrigin(path="")
        folded = _folded(value)
        if not folded:
            return _origin(None)
        call = self._outputs.with_text(folded)
        if call:
            return _origin(call)
        # A text the agent wrote itself. What matters is an address or number it took from a tool.
        for identifier in _identifiers(folded):
            if self._identifiers_left == 0:
                break
            self._identifiers_left -= 1
            if not self._request.contains(identifier):
                call = self._outputs.with_text(identifier)
                if call:
                    return _origin(call)
        return _origin(None)


def _origin(call: PastCall | None) -> Origin:
    if call is None:
        return UnknownOrigin(path="")
    return ToolOutputOrigin(path="", call_id=call.id, tool=call.tool)
