"""Exercise reading the Touches line in a work brief."""

import pytest

from tbhbdev.support.touches import parse_touches


def test_parse_touches_strips_backticks_and_commas() -> None:
    brief = "# Build\n\nTouches: `a/b.py`, `c/d_test.py`\n\nBody"
    assert parse_touches(brief) == ["a/b.py", "c/d_test.py"]


def test_parse_touches_without_line_raises() -> None:
    with pytest.raises(ValueError, match="Touches:"):
        parse_touches("# Build\n\nNo list here")


def test_parse_touches_rejects_parenthesized_note() -> None:
    with pytest.raises(ValueError, match=r"\(only the new file\)"):
        parse_touches("Touches: a/b.py (only the new file)")


def test_parse_touches_rejects_bracketed_note() -> None:
    with pytest.raises(ValueError, match=r"\[maybe\]"):
        parse_touches("Touches: a/b.py [maybe]")


def test_parse_touches_rejects_glob_token() -> None:
    with pytest.raises(ValueError, match=r"a/\*\.py"):
        parse_touches("Touches: x.py a/*.py")
