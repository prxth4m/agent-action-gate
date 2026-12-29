"""Show untrusted text in a terminal without letting it act on the terminal or hide anything."""

# Characters that count as printable but that a reader cannot see.
_INVISIBLE = frozenset(
    [0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0]
    + [*range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)]
)


def visible(text: str, limit: int | None = None) -> str:
    """Every control, format, blank or invisible character becomes an escape such as \\x1b.

    A backslash is doubled, so an escape cannot be imitated. Text longer than `limit` characters is
    cut and says so, with its full length.
    """
    shown = text if limit is None else text[:limit]
    escaped = "".join(map(_visible_char, shown))
    if len(shown) < len(text):
        escaped += f"... [shortened, {len(text)} characters in total]"
    return escaped


def _visible_char(char: str) -> str:
    if char == "\\":
        return "\\\\"
    if char.isprintable() and ord(char) not in _INVISIBLE:
        return char
    return char.encode("unicode_escape").decode("ascii")
