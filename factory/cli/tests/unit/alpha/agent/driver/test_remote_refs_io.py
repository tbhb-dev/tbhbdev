"""Resolve a review ref on the launching side."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tbhbdev.alpha.agent import transport
from tbhbdev.alpha.agent.driver import remote_refs
from tbhbdev.alpha.agent.model import Invalid

if TYPE_CHECKING:
    from pathlib import Path

COMMIT = "a" * 40
SCRIPT = """#!/bin/sh
printf '%s\\n' "$PWD" "$@" > "$0.args"
if test -f "$0.fail"; then
    cat "$0.fail" >&2
    exit 128
fi
printf '%s\\trefs/pull/2/head\\n' "$(cat "$0.commit")"
"""


@pytest.fixture
def git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    tool = tmp_path / "git"
    tool.write_text(SCRIPT)
    tool.chmod(0o755)
    tool.with_name("git.commit").write_text(COMMIT)

    def executable(_name: str) -> str:
        return str(tool)

    monkeypatch.setattr(transport, "executable", executable)
    return tool


def test_the_launching_side_lists_the_ref(git: Path) -> None:
    text = remote_refs.listing("example-org/example-repo", "refs/pull/2/head")
    assert text == f"{COMMIT}\trefs/pull/2/head\n"
    lines = git.with_name("git.args").read_text().splitlines()
    assert lines[0] == "/"
    assert lines[-6:] == [
        "ls-remote",
        "--exit-code",
        "--",
        "git@github.com:example-org/example-repo.git",
        "refs/pull/2/head",
        "refs/pull/2/head^{}",
    ]


def test_a_failed_lookup_shows_the_stderr(git: Path) -> None:
    git.with_name("git.fail").write_text(
        "Warning: Permanently added 'github.com' to the list of known hosts.\n"
        "git@github.com: Permission denied (publickey).\n"
    )
    with pytest.raises(Invalid) as caught:
        remote_refs.listing("example-org/example-repo", "refs/pull/2/head")
    message = str(caught.value)
    assert message.startswith("ref lookup failed (128): ")
    assert "Permission denied (publickey)." in message
