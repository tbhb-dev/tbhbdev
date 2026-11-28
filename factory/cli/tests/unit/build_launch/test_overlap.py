"""Exercise the build overlap check on briefs and open pull request files."""

import pytest

from tbhbdev.build_launch import overlap as bo


def test_parse_touches_strips_backticks_and_commas() -> None:
    brief = "# Build\n\nTouches: `a/b.py`, `c/d_test.py`\n\nBody"
    assert bo.parse_touches(brief) == ["a/b.py", "c/d_test.py"]


def test_parse_touches_without_line_raises() -> None:
    with pytest.raises(ValueError, match="Touches:"):
        bo.parse_touches("# Build\n\nNo list here")


def test_parse_touches_rejects_parenthesized_note() -> None:
    with pytest.raises(ValueError, match=r"\(only the new file\)"):
        bo.parse_touches("Touches: a/b.py (only the new file)")


def test_parse_touches_rejects_bracketed_note() -> None:
    with pytest.raises(ValueError, match=r"\[maybe\]"):
        bo.parse_touches("Touches: a/b.py [maybe]")


def test_parse_touches_rejects_glob_token() -> None:
    with pytest.raises(ValueError, match=r"a/\*\.py"):
        bo.parse_touches("Touches: x.py a/*.py")


def test_open_pr_changing_touched_file_refuses() -> None:
    result = bo.overlaps(["a/b.py", "c.py"], {7: ("Edit b", ["a/b.py", "z.py"])})
    assert result.refusals == [(7, "Edit b", ["a/b.py"])]
    assert result.notes == []
    assert result.refused
    assert "7" in result.message
    assert "a/b.py" in result.message


def test_no_shared_file_does_not_refuse() -> None:
    result = bo.overlaps(["a/b.py"], {7: ("Other", ["c/d.py"])})
    assert not result.refused
    assert result.refusals == []


@pytest.mark.parametrize("changed", ["a/b.pyc", "a/b.py/x", "xa/b.py", "a/b"])
def test_match_is_exact_on_whole_path(changed: str) -> None:
    assert not bo.overlaps(["a/b.py"], {1: ("T", [changed])}).refused


def test_touched_folder_is_skipped() -> None:
    result = bo.overlaps(["a/"], {1: ("T", ["a/", "a/b.py"])})
    assert not result.refused
    assert result.notes == []


@pytest.mark.parametrize("listing", ["x/BUILD.bazel", "BUILD", "uv.lock", "a/b.lock"])
def test_listing_file_overlap_is_a_note(listing: str) -> None:
    result = bo.overlaps([listing], {3: ("T", [listing])})
    assert not result.refused
    assert result.notes == [(3, "T", [listing])]


def test_listing_overlap_with_real_file_still_refuses() -> None:
    result = bo.overlaps(
        ["x/BUILD.bazel", "a/b.py"],
        {3: ("T", ["x/BUILD.bazel", "a/b.py"])},
    )
    assert result.refused
    assert result.refusals == [(3, "T", ["a/b.py"])]
    assert result.notes == [(3, "T", ["x/BUILD.bazel"])]
