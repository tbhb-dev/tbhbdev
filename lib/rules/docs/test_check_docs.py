# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Unit tests for the standards_docs and arc42_docs checker."""

from types import SimpleNamespace
from typing import TYPE_CHECKING

from docs import check_docs

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

HOW = "## How it's"
GOOD = (
    "---\ntype: Standard\nid: sample\npractice: dev\ntitle: S\ndescription: D.\n"
    'status: active\nowner: tools\nupdated: "2026-12-07"\n---\n# S\n## Purpose\nW.\n'
    "```md\n# Fake\n[x](no.md)\n```\n## Scope\nS.\n## Rules\n"
    "| ID | Level | Rule | Reason | `enforced_by` |\n| --- | --- | --- | --- | --- |\n"
    "| `sample-001` | `must` | C. | W. | PR review |\n## How it's checked\nPR.\n"
    "## Exceptions\nNone.\n## Related\n- [Idx](README.md)\n- [E](https://x.com)\n"
)


def _w(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def test_standard(tmp_path: Path) -> None:
    assert check_docs.check_tree(tmp_path, "standard") == ["no Markdown files found"]
    _w(tmp_path, "sample.md", GOOD)
    _w(tmp_path, "README.md", "# Index\n- [S](sample.md)\n")
    assert check_docs.check_tree(tmp_path, "standard") == []

    bad = tmp_path / "bad"
    for name, body in {
        "README.md": "# Index\n",
        "missing.md": "# S\n## Purpose\n",
        "bad_yaml.md": "---\n: [\n---\n# B\n",
        "non_map.md": "---\n- x\n---\n# L\n",
        "headings.md": GOOD.replace("## Scope\n", "## Extra\n"),
        "mismatch.md": GOOD.replace("`sample-001`", "`wrong-001`"),
        "dup.md": GOOD.replace(
            HOW,
            f"| `sample-001` | `must` | D. | W. | PR review |\n{HOW}",
        ),
        "no_tbl.md": GOOD.replace(
            "| ID | Level | Rule | Reason | `enforced_by` |", "| ID |"
        ),
    }.items():
        _w(bad, name, body)
    errs = check_docs.check_tree(bad, "standard")
    msgs = (
        "missing YAML",
        "invalid YAML",
        "YAML mapping",
        "headings must be",
        "wrong-001",
        "duplicate rule",
        "missing rules",
    )
    for m in msgs:
        assert any(m in e for e in errs)


def _std_errs(root: Path, body: str, checks: set[str] | None = None) -> list[str]:
    _w(root, "sample.md", body)
    return check_docs.check_tree(root, "standard", checks=checks)


def test_enforcement(tmp_path: Path) -> None:
    cited = GOOD.replace("PR review |", "`//a:b_test` |")
    for name, body, want in (
        ("missing", GOOD.replace("PR review", " "), "enforced_by is empty"),
        ("none", GOOD.replace("PR review", "TBD"), "enforced_by is empty"),
        ("prose", GOOD.replace("PR review", "Authors decide"), "cites no check"),
        (
            "retired",
            GOOD.replace(HOW, f"### Retired IDs (never reused)\n`sample-001`\n{HOW}"),
            "sample-001 is retired",
        ),
        (
            "retired_inline",
            GOOD.replace(HOW, f"**Retired IDs (never reused):** sample-001.\n{HOW}"),
            "sample-001 is retired",
        ),
    ):
        errs = _std_errs(tmp_path / name, body)
        assert any(want in e for e in errs), (name, errs)
    assert _std_errs(tmp_path / "ok", GOOD) == []
    other = "**Retired IDs (never reused):** none.\n`sample-002`"
    retired = GOOD.replace(HOW, f"{other}\n{HOW}")
    assert _std_errs(tmp_path / "other", retired) == []

    assert _std_errs(tmp_path / "reg_ok", cited, {"//a:b_test"}) == []
    assert _std_errs(tmp_path / "uncited", GOOD, {"//a:b_test"}) == []
    errs = _std_errs(tmp_path / "unknown", cited, {"//a:c_test"})
    assert any("unknown check //a:b_test" in e for e in errs)


def test_inline_exceptions(tmp_path: Path) -> None:
    def page(line: str) -> str:
        return GOOD.replace("None.\n", f"None.\n{line}\n")

    ok = "`// ast-grep-ignore: sample-001 -- legacy fixture` beside the call."
    assert _std_errs(tmp_path / "ok", page(ok)) == []
    doc = "`ast-grep-ignore: <rule-id> -- <reason>` is the documented form."
    assert _std_errs(tmp_path / "doc", page(doc)) == []
    for name, line in (
        ("other_placeholder", "// ast-grep-ignore: <other> -- why"),
        ("placeholder_no_reason", "// ast-grep-ignore: <rule-id>"),
        ("placeholder_blank_reason", "// ast-grep-ignore: <rule-id> --  "),
        ("no_reason", "// ast-grep-ignore: sample-001"),
        ("blank_reason", "// ast-grep-ignore: sample-001 --  "),
        ("no_id", "// ast-grep-ignore: -- legacy fixture"),
        ("blanket", "// ast-grep-ignore"),
    ):
        errs = _std_errs(tmp_path / name, page(line))
        assert any("inline exception needs a rule ID and a reason" in e for e in errs)


def test_standards_row_documents_exception_syntax(tmp_path: Path) -> None:
    # The standards-008 row of docs/standards/standards.md, verbatim.
    row = (
        "| `standards-008` | `must` | Record an inline exception as "
        "`ast-grep-ignore: <rule-id> -- <reason>`. | A reader can trace each "
        "departure to one rule and the reason for it. | PR review |"
    )
    body = GOOD.replace("| `sample-001` | `must` | C. | W. | PR review |", row)
    errs = _std_errs(tmp_path, body)
    assert not any("inline exception" in e for e in errs)


def test_arc42(tmp_path: Path) -> None:
    good = tmp_path / "good"
    for i in range(1, 13):
        _w(good, f"{i:02d}-s.md", f"# {i}. S\n[Design](../../factory/docs/d.md)\n")
    _w(good, "appendix-a.md", "---\ntitle: A\n---\n# A\nBody.\n")
    _w(good, "README.md", "# Arch\n[S1](01-s.md)\n")
    assert check_docs.check_tree(good, "arc42", all_sec=True) == []

    bad = tmp_path / "bad"
    _w(bad, "01-intro.md", "# 2. Wrong\nBody.\n")
    _w(bad, "bad.md", "---\n: [\n---\n# Bad\n")
    bad_errs = check_docs.check_tree(bad, "arc42", all_sec=True)
    for m in ("section 1", "invalid YAML", "missing arc42 section 02"):
        assert any(m in e for e in bad_errs)


def test_cue_vet_and_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _w(tmp_path, "sample.md", GOOD)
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
    errs = check_docs.check_tree(tmp_path, "standard", req_cue=True)
    assert any("cue binary" in e for e in errs)
    monkeypatch.setattr(check_docs.shutil, "which", _has_cue)
    monkeypatch.setattr(check_docs.subprocess, "run", _ok)
    assert check_docs.check_tree(tmp_path, "standard", req_cue=True) == []
    monkeypatch.setattr(check_docs.subprocess, "run", _bad)
    arc = tmp_path / "arc"
    _w(arc, "01-intro.md", "# 1. Intro\nBody.\n")
    errs = check_docs.check_tree(arc, "arc42", all_sec=False)
    assert any("bad field" in e for e in errs)
    monkeypatch.setattr(check_docs.subprocess, "run", _ok)
    assert (
        check_docs.main(["--kind", "arc42", "--no-require-all-sections", str(arc)]) == 0
    )
    assert check_docs.main(["--kind", "arc42", str(arc)]) == 1
    _w(tmp_path, "sample.md", GOOD.replace("PR review |", "`//a:b_test` |"))
    listed = _w(tmp_path, "checks.txt", "//a:c_test\n\n")
    args = ["--kind", "standard", "--checks", str(listed), str(tmp_path)]
    assert check_docs.main(args) == 1
