"""Tests for walking executable paths and their links."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev.support.host_tools import executable_links

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("relative", [False, True])
def test_executable_links_follow_directory_aliases_after_parent_components(
    tmp_path: Path, relative: bool
) -> None:
    release = tmp_path / "release"
    (release / "bin").mkdir(parents=True)
    codex = release / "bin/codex"
    codex.write_text("binary")
    codex.chmod(0o700)
    directory = tmp_path / "bin"
    directory.mkdir()
    current = tmp_path / "current"
    current.symlink_to(
        release.relative_to(tmp_path) if relative else release, target_is_directory=True
    )
    alias = directory / "codex"
    alias.symlink_to("../current/bin/codex" if relative else current / "bin/codex")
    assert executable_links(alias) == (str(alias), str(current))


def test_executable_link_walk_refuses_missing_paths(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        executable_links(tmp_path / "missing")
