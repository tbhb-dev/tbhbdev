# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Unit tests for the standards_docs and arc42_docs checker."""

from types import SimpleNamespace
from typing import TYPE_CHECKING

from docs import check_docs

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

GOOD_STD = (
    "---\ntype: Standard\nid: sample\npractice: dev\ntitle: Sample\n"
    'description: Desc.\nstatus: active\nowner: tools\nupdated: "2026-12-07"\n---\n'
    "# Sample\n## Purpose\nWhy.\n```md\n# Fake\n[x](no.md)\n```\n## Scope\nS.\n"
    "## Rules\n| ID | Level | Rule | Reason | `enforced_by` |\n"
    "| --- | --- | --- | --- | --- |\n"
    "| `sample-001` | `must` | Clear. | Why. | Review |\n"
    "## How it's checked\nPR.\n## Exceptions\nNone.\n"
    "## Related\n- [Index](README.md)\n- [Ext](https://example.com)\n"
)


def _w(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def test_empty_and_good_standard(tmp_path: Path) -> None:
    assert check_docs.check_tree(tmp_path, "standard") == ["no Markdown files found"]
    _w(tmp_path, "sample.md", GOOD_STD)
    _w(tmp_path, "README.md", "# Index\n- [Sample](sample.md)\n")
    assert check_docs.check_tree(tmp_path, "standard") == []


def test_standard_errors(tmp_path: Path) -> None:
    _w(tmp_path, "README.md", "# Index\n")
    _w(tmp_path, "missing.md", "# Sample\n## Purpose\n")
    _w(tmp_path, "bad_yaml.md", "---\n: [\n---\n# Bad\n")
    _w(tmp_path, "non_map.md", "---\n- item\n---\n# List\n")
    _w(tmp_path, "headings.md", GOOD_STD.replace("## Scope\n", "## Extra\n"))
    _w(tmp_path, "mismatch.md", GOOD_STD.replace("`sample-001`", "`wrong-001`"))
    dup = "| `sample-001` | `must` | Dup. | Why. | Review |\n"
    _w(
        tmp_path,
        "dup.md",
        GOOD_STD.replace("## How it's checked", dup + "## How it's checked"),
    )
    _w(
        tmp_path,
        "no_tbl.md",
        GOOD_STD.replace("| ID | Level | Rule | Reason | `enforced_by` |", "| ID |"),
    )
    errs = check_docs.check_tree(tmp_path, "standard")
    for msg in (
        "missing YAML",
        "invalid YAML",
        "YAML mapping",
        "headings must be",
        "wrong-001",
        "duplicate rule",
        "missing rules",
    ):
        assert any(msg in e for e in errs)


def test_links_and_arc42(tmp_path: Path) -> None:
    sub = tmp_path / "docs"
    _w(sub, "01-intro.md", "# 1. Intro\n[Missing](nope.md) [Escape](../out.md)\n")
    link_errs = check_docs.check_tree(sub, "arc42", require_all_sections=False)
    assert any("broken link: nope.md" in e for e in link_errs)
    assert any("link escapes root: ../out.md" in e for e in link_errs)

    good = tmp_path / "good"
    for i in range(1, 13):
        _w(good, f"{i:02d}-section.md", f"# {i}. S{i}\nBody.\n")
    _w(good, "appendix-a.md", "---\ntitle: App A\n---\n# App A\nExtra.\n")
    _w(good, "README.md", "# Arch\n[S1](01-section.md)\n")
    assert check_docs.check_tree(good, "arc42", require_all_sections=True) == []

    bad = tmp_path / "bad"
    _w(bad, "01-intro.md", "# 2. Wrong\nBody.\n")
    _w(bad, "bad.md", "---\n: [\n---\n# Bad\n")
    bad_errs = check_docs.check_tree(bad, "arc42", require_all_sections=True)
    assert any("section 1" in e for e in bad_errs)
    assert any("invalid YAML" in e for e in bad_errs)
    assert any("missing arc42 section 02" in e for e in bad_errs)


def test_cue_vet_and_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _w(tmp_path, "sample.md", GOOD_STD)
    _w(tmp_path, "README.md", "# Index\n")

    def _no_cue(_n: str) -> None:
        return None

    def _has_cue(_n: str) -> str:
        return "/usr/bin/cue"

    def _ok(*_a: object, **_k: object) -> SimpleNamespace:
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    def _bad(*_a: object, **_k: object) -> SimpleNamespace:
        return SimpleNamespace(returncode=1, stderr="bad field", stdout="")

    monkeypatch.setattr(check_docs.shutil, "which", _no_cue)
    assert any(
        "cue binary" in e
        for e in check_docs.check_tree(tmp_path, "standard", require_cue=True)
    )
    monkeypatch.setattr(check_docs.shutil, "which", _has_cue)
    monkeypatch.setattr(check_docs.subprocess, "run", _ok)
    assert check_docs.check_tree(tmp_path, "standard", require_cue=True) == []
    monkeypatch.setattr(check_docs.subprocess, "run", _bad)
    arc = tmp_path / "arc"
    _w(arc, "01-intro.md", "# 1. Intro\nBody.\n")
    assert any(
        "bad field" in e
        for e in check_docs.check_tree(arc, "arc42", require_all_sections=False)
    )
    monkeypatch.setattr(check_docs.subprocess, "run", _ok)
    assert (
        check_docs.main(["--kind", "arc42", "--no-require-all-sections", str(arc)]) == 0
    )
    assert check_docs.main(["--kind", "arc42", str(arc)]) == 1
