"""Collect design files from the launcher's private directory."""

import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import design_context

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("form", ["fenced", "plain"])
def test_collect_reads_only_cited_design_files(
    tmp_path: Path, isolated_home: Path, form: str
) -> None:
    root = tmp_path / "vault" / "Designs"
    design = root / "sample"
    design.mkdir(parents=True)
    (design / "README.md").write_text("private fixture\n")
    (design / "appendix.md").write_text("private appendix\n")
    (root / "unrelated.md").write_text("unrelated\n")
    config = isolated_home / ".xdg-config" / "tbhbdev" / "config.toml"
    config.parent.mkdir(parents=True)
    config.write_text(f'[designs]\nroot = "{root}"\n')
    section = (
        "Read [the design](../Designs/sample#Behavior) and `Designs/sample/appendix`."
    )
    issue = (
        f"Example citation `Designs/unrelated.md`.\n\n```issue\n{section}\n```\n"
        if form == "fenced"
        else section
    )
    packed = design_context.collect(issue)
    assert packed is not None
    assert json.loads(packed) == {
        "sample/README.md": "private fixture\n",
        "sample/appendix.md": "private appendix\n",
    }


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("unconfigured", r"Set \[designs\] root"),
        ("empty", "has no Markdown files"),
        ("missing", "missing or invalid Markdown"),
        ("symlink", "contains a symlink"),
        ("credential", "refused: token prefix"),
        ("oversized", "exceed the launch size limit"),
        ("escaped", "exceed the launch size limit"),
    ],
)
def test_collect_refuses_unavailable_or_unsafe_designs(
    tmp_path: Path, isolated_home: Path, problem: str, message: str
) -> None:
    root = tmp_path / "designs"
    root.mkdir()
    source = root / "sample.md"
    if problem != "unconfigured":
        config = isolated_home / ".xdg-config" / "tbhbdev" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(f'[designs]\nroot = "{root}"\n')
    if problem == "symlink":
        outside = tmp_path / "outside.md"
        outside.write_text("Out of scope\n")
        source.symlink_to(outside)
    elif problem == "empty":
        source.mkdir()
    elif problem == "credential":
        source.write_text("ghp_" + "example")
    elif problem == "oversized":
        source.write_text("a" * (8 * 1024 * 1024 + 1))
    elif problem == "escaped":
        source.write_text("\n" * (5 * 1024 * 1024))
    with pytest.raises(ValueError, match=message):
        design_context.collect("Read `Designs/sample.md`.")
