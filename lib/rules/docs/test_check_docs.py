# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Unit tests for the standards_docs and arc42_docs checker."""

from types import SimpleNamespace
from typing import TYPE_CHECKING

from docs import check_docs

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

GOOD_STANDARD = """---
type: Standard
id: sample
practice: software-development
title: Sample standard
description: A sample standard for testing.
status: active
owner: tools
updated: "2026-12-07"
---

# Sample standard

## Purpose

Explain why this standard exists.

```markdown
# Not a heading
[not a link](missing.md)
```

## Scope

Applies to sample files.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `sample-001` | `must` | Keep rules clear. | Clear criteria. | PR review |

## How it's checked

Reviewed on pull requests.

## Exceptions

This standard has no exceptions.

## Related

- [Index](README.md)
- [External](https://example.com)
"""


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_empty_tree_fails(tmp_path: Path) -> None:
    assert check_docs.check_tree(tmp_path, kind="standard") == [
        "no Markdown files found"
    ]


def test_standard_good_passes(tmp_path: Path) -> None:
    _write(tmp_path, "sample.md", GOOD_STANDARD)
    _write(tmp_path, "README.md", "# Index\n\n- [Sample](sample.md)\n")
    assert check_docs.check_tree(tmp_path, kind="standard") == []


def test_standard_frontmatter_errors(tmp_path: Path) -> None:
    _write(tmp_path, "missing.md", "# Sample\n\n## Purpose\n")
    _write(tmp_path, "bad_yaml.md", "---\n: [\n---\n# Bad\n")
    _write(tmp_path, "non_map.md", "---\n- item\n---\n# List\n")
    errors = check_docs.check_tree(tmp_path, kind="standard")
    assert any("missing YAML frontmatter" in e for e in errors)
    assert any("invalid YAML frontmatter" in e for e in errors)
    assert any("YAML mapping" in e for e in errors)


def test_standard_heading_and_rule_errors(tmp_path: Path) -> None:
    _write(tmp_path, "README.md", "# Index\n")
    _write(tmp_path, "headings.md", GOOD_STANDARD.replace("## Scope\n", "## Extra\n"))
    _write(
        tmp_path, "mismatch.md", GOOD_STANDARD.replace("`sample-001`", "`wrong-001`")
    )
    dup_row = "| `sample-001` | `must` | Duplicate. | Reason. | Review |\n"
    _write(
        tmp_path,
        "dup.md",
        GOOD_STANDARD.replace("## How it's checked", dup_row + "\n## How it's checked"),
    )
    bad_table = GOOD_STANDARD.replace(
        "| ID | Level | Rule | Reason | `enforced_by` |", "| ID | Rule |"
    )
    _write(tmp_path, "bad_table.md", bad_table)
    errors = check_docs.check_tree(tmp_path, kind="standard")
    assert any("headings must be" in e for e in errors)
    assert any("wrong-001" in e for e in errors)
    assert any("duplicate rule id" in e for e in errors)
    assert len(errors) >= 4


def test_links_broken_and_escaping(tmp_path: Path) -> None:
    sub = tmp_path / "docs"
    _write(sub, "01-intro.md", "# 1. Intro\n\n[Missing](nope.md) [Escape](../out.md)\n")
    errors = check_docs.check_tree(sub, kind="arc42", require_all_sections=False)
    assert any("broken link: nope.md" in e for e in errors)
    assert any("link escapes root: ../out.md" in e for e in errors)


def test_arc42_good_and_optional_frontmatter(tmp_path: Path) -> None:
    for i in range(1, 13):
        _write(tmp_path, f"{i:02d}-section.md", f"# {i}. Section {i}\n\nContent.\n")
    _write(
        tmp_path,
        "appendix-a.md",
        "---\ntitle: Appendix A\n---\n# Appendix A\n\nExtra.\n",
    )
    _write(tmp_path, "README.md", "# Architecture\n\n[Section 1](01-section.md)\n")
    assert (
        check_docs.check_tree(tmp_path, kind="arc42", require_all_sections=True) == []
    )


def test_arc42_errors(tmp_path: Path) -> None:
    _write(tmp_path, "01-intro.md", "# 2. Wrong\n\nContent.\n")
    _write(tmp_path, "bad.md", "---\n: [\n---\n# Bad\n")
    errors = check_docs.check_tree(tmp_path, kind="arc42", require_all_sections=True)
    assert any("must start with section 1" in e for e in errors)
    assert any("invalid YAML frontmatter" in e for e in errors)
    assert any("missing arc42 section 02" in e for e in errors)


def test_cue_vet_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path, "sample.md", GOOD_STANDARD)
    _write(tmp_path, "README.md", "# Index\n")

    def _no_cue(_name: str) -> None:
        return None

    def _has_cue(_name: str) -> str:
        return "/usr/bin/cue"

    def _ok_run(*_args: object, **_kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    def _bad_run(*_args: object, **_kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(returncode=1, stderr="bad field", stdout="")

    # Missing cue when required.
    monkeypatch.setattr(check_docs.shutil, "which", _no_cue)
    errors = check_docs.check_tree(tmp_path, kind="standard", require_cue=True)
    assert any("cue binary not found" in e for e in errors)

    # Cue passes, then fails.
    monkeypatch.setattr(check_docs.shutil, "which", _has_cue)
    monkeypatch.setattr(check_docs.subprocess, "run", _ok_run)
    assert check_docs.check_tree(tmp_path, kind="standard", require_cue=True) == []

    monkeypatch.setattr(check_docs.subprocess, "run", _bad_run)
    arc_dir = tmp_path / "arc"
    _write(arc_dir, "01-intro.md", "# 1. Intro\n\nBody.\n")
    assert any(
        "bad field" in e
        for e in check_docs.check_tree(
            arc_dir, kind="arc42", require_all_sections=False
        )
    )


def test_main_exit_codes(tmp_path: Path) -> None:
    _write(tmp_path, "01-intro.md", "# 1. Intro\n\nBody.\n")
    assert (
        check_docs.main(["--kind", "arc42", "--no-require-all-sections", str(tmp_path)])
        == 0
    )
    assert check_docs.main(["--kind", "arc42", str(tmp_path)]) == 1
