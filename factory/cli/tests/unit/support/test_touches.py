"""Exercise reading the Touches line in a work brief."""

import pytest

from tbhbdev.support.touches import parse_touches


def test_parse_touches_strips_backticks_and_commas() -> None:
    brief = "# Build\n\nTouches: `a/b.py`, `c/d_test.py`\n\nBody"
    assert parse_touches(brief) == ["a/b.py", "c/d_test.py"]


def test_parse_touches_without_line_raises() -> None:
    with pytest.raises(ValueError, match="Touches:"):
        parse_touches("# Build\n\nNo list here")


def test_parse_touches_skips_notes_and_globs() -> None:
    assert parse_touches("Touches: a/b.py (note) x/*.py") == ["a/b.py"]


def test_parse_touches_skips_multiword_notes() -> None:
    brief = "Touches: a/b.py (only the new file) [see notes] c/d.py"
    assert parse_touches(brief) == ["a/b.py", "c/d.py"]


def test_parse_touches_skips_globs_with_character_classes() -> None:
    assert parse_touches("Touches: x.py a/[bc].py [ab]/d.py") == ["x.py"]
