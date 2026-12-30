"""Show untrusted text in a terminal without letting it act on the terminal or hide anything."""

import unicodedata
from collections.abc import Iterator

MAX_MARKS = 2
# Characters that count as printable but that a reader cannot see.
_INVISIBLE = frozenset(
    [0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0]
    + [*range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)]
)


def visible(text: str, limit: int | None = None) -> str:
    """Every control, format, blank or invisible character becomes an escape such as \\x1b.

    So do letters written from right to left, and a third mark on one letter.

    A backslash is doubled, so an escape cannot be imitated. Text longer than `limit` characters is
    cut and says so, with its full length.
    """
    shown = text if limit is None else text[:limit]
    escaped = "".join(map(_visible_char, shown))
    # Marks on top of each other would cover the lines above.
    if not escaped.isascii():
        escaped = _limit_marks(escaped)
    if len(shown) < len(text):
        escaped += f"... [shortened, {len(text)} characters in total]"
    return escaped


def by_cells(text: str) -> Iterator[tuple[str, int]]:
    """The characters of a visible text, each with its marks, and how wide they are at most."""
    cluster, cells = "", 0
    for char in text:
        if cluster and not _is_mark(char):
            yield cluster, cells
            cluster, cells = "", 0
        cluster += char
        # Terminals do not agree on marks, so they count as one cell.
        cells += 2 if unicodedata.east_asian_width(char) in "WFA" else 1
    if cluster:
        yield cluster, cells


def _limit_marks(text: str) -> str:
    result, marks = [], 0
    for char in text:
        marks = marks + 1 if _is_mark(char) else 0
        result.append(char if marks <= MAX_MARKS else _escape(char))
    return "".join(result)


def _is_mark(char: str) -> bool:
    return unicodedata.category(char) in ("Mn", "Me")


def _visible_char(char: str) -> str:
    if char == "\\":
        return "\\\\"
    # Terminals turn a line with letters written from right to left around, so that its parts
    # change places. An account number could then stand beside the wrong name.
    from_right = unicodedata.bidirectional(char) in ("R", "AL", "AN")
    if char.isprintable() and not from_right and ord(char) not in _INVISIBLE:
        return char
    return _escape(char)


def _escape(char: str) -> str:
    return char.encode("unicode_escape").decode("ascii")
