"""Exercise the Touches syntax in work briefs."""

import pytest

from tbhbdev.support.touches import parse_touches


def test_parse_touches_strips_backticks_and_commas() -> None:
    brief = "# Build\n\nTouches: `a/b.py`, `c/d_test.py`\n\nBody"
    assert parse_touches(brief) == ["a/b.py", "c/d_test.py"]


def test_parse_touches_without_line_raises() -> None:
    with pytest.raises(ValueError, match="Touches:"):
        parse_touches("# Build\n\nNo list here")


@pytest.mark.parametrize(
    ("brief", "message"),
    [
        ("Touches: a/b.py (only the new file)", r"\(only the new file\)"),
        ("Touches: a/b.py [maybe]", r"\[maybe\]"),
        ("Touches: x.py a/*.py", r"a/\*\.py"),
    ],
)
def test_parse_touches_rejects_non_path_text(brief: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_touches(brief)


def test_parse_touches_accepts_an_empty_line() -> None:
    assert parse_touches("Touches:\n") == []


def test_parse_touches_reads_a_line_range() -> None:
    assert parse_touches("Touches: a/b.py:3-9 c.py") == ["a/b.py:3-9", "c.py"]
