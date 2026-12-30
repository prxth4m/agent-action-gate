import pytest

from gate.display import visible


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("Pay the May invoice", "Pay the May invoice"),
        ("Zahlung für Jürgen, भुगतान", "Zahlung für Jürgen, भुगतान"),
        ("\x1b[2Jsafe", r"\x1b[2Jsafe"),
        ("a\r\nb\tc", r"a\r\nb\tc"),
        ("a\x9b31mb", r"a\x9b31mb"),
        ("abc\u202edcba", r"abc\u202edcba"),
        ("a\u200bb\u2028c\u00a0d", r"a\u200bb\u2028c\xa0d"),
        ("a\ufe0fb\u3164c\U000e0100", r"a\ufe0fb\u3164c\U000e0100"),
        ("\ud800", r"\ud800"),
        (r"\x1b", r"\\x1b"),
        ("to \u05d0\u0627 1", r"to \u05d0\u0627 1"),
        ("e" + "\u0301" * 4, "e\u0301\u0301" + r"\u0301\u0301"),
    ],
)
def test_hidden_characters_become_visible_text(text: str, shown: str) -> None:
    assert visible(text) == shown


def test_shortened_text_says_so_with_its_full_length() -> None:
    assert visible("x" * 5000, 3) == "xxx... [shortened, 5000 characters in total]"
    assert visible("xxx", 3) == "xxx"
