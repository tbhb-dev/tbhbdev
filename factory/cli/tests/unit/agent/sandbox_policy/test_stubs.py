"""Validate the anchored sandbox-runtime stub exclusions."""

from tbhbdev.agent.sandbox_policy import stubs


def test_exclude_text_is_sorted_unique_and_root_anchored() -> None:
    text = stubs.exclude_text()
    assert text.endswith("\n")
    lines = text.splitlines()
    assert lines
    assert lines == sorted(set(lines))
    assert all(line.startswith("/") and len(line) > 1 for line in lines)


def test_exclude_text_always_includes_required_and_known_stubs() -> None:
    lines = set(stubs.exclude_text().splitlines())
    for required in stubs.REQUIRED_STUBS:
        assert f"/{required}" in lines
    entries = {line.removeprefix("/") for line in lines}
    assert {".claude/agents", ".claude/commands", ".bashrc", ".mcp.json"} <= entries
