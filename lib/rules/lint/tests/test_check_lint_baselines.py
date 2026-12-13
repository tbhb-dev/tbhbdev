# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import os
import shutil
import subprocess
import sys
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from lint.check_lint_baselines import (
    check,
    classify_go_source,
    go_ceilings,
    go_source_metrics,
    main,
    source_metrics,
)
from lint.private.git_read import git_output

CLI = "factory/cli"
CONFIG = f"{CLI}/pyproject.toml"
GO_PROJECT = "factory/example"
GO_CONFIG = f"{GO_PROJECT}/go-lint-baselines.toml"
GO_LIMITS = "max-module-lines = 400\nmax-test-lines = 800\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git_output(tmp_path, "init", "-q")
    git_output(tmp_path, "config", "user.name", "Test User")
    git_output(tmp_path, "config", "user.email", "test@example.com")
    git_output(tmp_path, "config", "commit.gpgsign", "false")
    return tmp_path


def write(repo: Path, name: str, content: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def commit(repo: Path) -> str:
    git_output(repo, "add", ".")
    git_output(repo, "commit", "-qm", "lint fixture")
    return git_output(repo, "rev-parse", "HEAD").decode().strip()


def configure(
    repo: Path, edge: str, module_limit: int = 400, test_limit: int = 800
) -> None:
    write(
        repo,
        CONFIG,
        f"""
[[tool.importlinter.contracts]]
id = "example"
ignore_imports = ["{edge}"]

[tool.lint-baselines]
max-module-lines = {module_limit}
max-test-lines = {test_limit}
""",
    )


def test_lint_baseline_growth(repo: Path) -> None:
    configure(repo, "a -> b")
    base = commit(repo)
    configure(repo, "a -> c", 401, 801)
    head = commit(repo)
    assert check(repo, base, head) == [
        f"{CONFIG}: example / a -> c grew from 0 to 1",
        f"{CONFIG}: lint-baselines / max-module-lines grew from 400 to 401",
        f"{CONFIG}: lint-baselines / max-test-lines grew from 800 to 801",
    ]


def configure_layers(repo: Path, layers: str, edge: str) -> None:
    write(
        repo,
        CONFIG,
        f"""
[[tool.importlinter.contracts]]
id = "example"
layers = ["{layers}"]
ignore_imports = ["{edge}"]

[tool.lint-baselines]
max-module-lines = 400
max-test-lines = 800
""",
    )


def test_tightened_layers_may_record_new_imports(repo: Path) -> None:
    configure_layers(repo, "a : b", "a -> b")
    base = commit(repo)
    configure_layers(repo, "a | b", "a -> c")
    tightened = commit(repo)
    configure_layers(repo, "a | b", "a -> d")
    regrown = commit(repo)
    assert check(repo, base, tightened) == []
    assert check(repo, tightened, regrown) == [
        f"{CONFIG}: example / a -> d grew from 0 to 1"
    ]


def test_lint_baseline_shrink_passes_and_regrowth_fails(repo: Path) -> None:
    configure(repo, "a -> b")
    full = commit(repo)
    path = repo / CONFIG
    path.write_text(path.read_text().replace('["a -> b"]', "[]"), encoding="utf-8")
    shrunk = commit(repo)
    configure(repo, "a -> b")
    regrown = commit(repo)
    assert check(repo, full, shrunk) == []
    assert check(repo, shrunk, regrown) == [
        f"{CONFIG}: example / a -> b grew from 0 to 1"
    ]


def test_lint_baselines_with_legacy_config(repo: Path) -> None:
    write(
        repo,
        CONFIG,
        """
[[tool.importlinter.contracts]]
id = "example"
ignore_imports = ["a -> b"]

[tool.pylint.format]
max-module-lines = 400
""",
    )
    base = commit(repo)
    configure(repo, "a -> b")
    assert check(repo, base, commit(repo)) == []


@pytest.mark.parametrize(("directory", "limit"), [("src", 400), ("tests", 800)])
def test_code_line_limits(repo: Path, directory: str, limit: int) -> None:
    configure(repo, "a -> b")
    base = commit(repo)
    path = f"{CLI}/{directory}/new.py"
    content = (
        '''# Module comment
"""A module docstring.

Its second paragraph.
"""

class Example:
    """A class docstring."""

    async def method(self):
        # Method comment
        """A method docstring."""
        pass  # Inline comment
'''
        + "pass\n" * (limit - 3)
    )
    write(repo, path, content)
    assert check(repo, base, commit(repo)) == []

    write(repo, path, content + "pass\n")
    assert check(repo, base, commit(repo)) == [
        f"{path}: {limit + 1} code lines (ceiling {limit})",
    ]


@pytest.mark.parametrize(("directory", "limit"), [("src", 400), ("tests", 800)])
def test_oversized_file_cannot_grow(repo: Path, directory: str, limit: int) -> None:
    configure(repo, "a -> b")
    path = f"{CLI}/{directory}/existing.py"
    oversized = "pass\n" * (limit + 1)
    write(repo, path, oversized)
    base = commit(repo)

    write(repo, path, '"""Added documentation."""\n# Added comment\n\n' + oversized)
    assert check(repo, base, commit(repo)) == []

    write(repo, path, oversized + "pass\n")
    assert check(repo, base, commit(repo)) == [
        f"{path}: {limit + 2} code lines (ceiling {limit + 1})",
    ]

    write(repo, path, "pass\n" * limit)
    assert check(repo, base, commit(repo)) == []


def test_count_strings_with_code() -> None:
    content = '''# coding: latin-1
"""Module docstring
"""; pass
def été(): ("First" " sentence."); pass
def other():
    ("docstring"
     " continuation")
    text = """A multiline value.

# This is part of the value.
"""
    "A string after the first statement."
if True:
    "A string in an if block."
def formatted():
    f"A string with {1}."
'''
    assert source_metrics(content.encode("latin-1")) == (11, {})


def test_count_with_bom_and_crlf() -> None:
    content = '"""Docstring.\r\n""";  # noqa: S105\r\n\r\npass\r\n'
    assert source_metrics(content.encode("utf-8-sig")) == (1, {"S105": 1})


def test_suppressions_follow_git_base(repo: Path) -> None:
    existing = f"{CLI}/src/existing.py"
    added = f"{CLI}/tests/new.py"
    write(repo, existing, "pass  # noqa: S105\n")
    old_base = commit(repo)

    write(repo, existing, "pass  # noqa: S105, S106\n")
    base = commit(repo)

    configure(repo, "a -> b")
    write(repo, added, 'text = "# noqa: S106"\n')
    head = commit(repo)
    assert check(repo, base, head) == []
    assert check(repo, old_base, head) == [
        f"{CLI}: S106 has 1 noqa suppressions (ceiling 0)",
    ]

    write(repo, existing, "pass  # noqa: S105\n")
    write(repo, added, "pass  # noqa: S105\n# ruff: noqa\n")
    head = commit(repo)
    assert check(repo, base, head) == [
        f"{CLI}: S105 has 2 noqa suppressions (ceiling 1)",
        f"{CLI}: all has 1 noqa suppressions (ceiling 0)",
    ]

    write(repo, existing, "pass\n")
    (repo / added).unlink()
    assert check(repo, base, commit(repo)) == []


def test_classify_go_source_preserves_literal_and_block_comment_lines() -> None:
    literal = "var raw = `// literal\n/* literal */`"
    assert classify_go_source(
        f"/* block\n*/package example // trailing\n{literal}"
    ) == (
        f"\npackage example \n{literal}",
        ["// trailing"],
    )


def test_classify_go_source_requires_generated_marker_at_start_of_line() -> None:
    marker = "// Code generated by a tool. DO NOT EDIT."
    assert classify_go_source(f"/* header */\n{marker}") is None
    assert classify_go_source(f"/* header */ {marker}") == (" ", [marker])


def test_go_count_comments_and_literals() -> None:
    content = r"""//go:build linux

/* Header
//nolint:ignored
*/
package example /* trailing comment */
var text = "before // after \"//nolint:ignored"
var slash = '/' //nolint:errcheck, revive // explanation
var raw = `literal
//nolint:ignored
// Code generated example. DO NOT EDIT.
`
/* comment */ var value = 1 + /* starts
comment */ 2 // trailing comment
//nolint // explanation
//nolint:errcheck,errcheck
//nolint:all
//nolint-ignore is ordinary prose
"""
    assert go_source_metrics(content.encode("utf-8-sig").replace(b"\n", b"\r\n")) == (
        9,
        {"errcheck": 2, "revive": 1, "(bare)": 1, "all": 1},
    )


def test_go_generated_header() -> None:
    assert (
        go_source_metrics(
            b"//go:build linux\n\n// Code generated by a tool. DO NOT EDIT.\n"
            b"package example //nolint\n"
        )
        is None
    )
    assert go_source_metrics(
        b"/*\n// Code generated by a tool. DO NOT EDIT.\n*/\n"
        b"package example\n// Code generated by a tool. DO NOT EDIT.\n"
    ) == (1, {})


@pytest.mark.parametrize(
    ("filename", "limit"), [("file_linux.go", 400), ("file_test.go", 800)]
)
def test_go_code_line_limits(repo: Path, filename: str, limit: int) -> None:
    path = f"{GO_PROJECT}/internal/{filename}"
    header = "//go:build linux\n\npackage example\n"
    regular = header + "var _ = 0\n" * (limit - 1)
    write(repo, path, regular + "var _ = 1\n")
    base = commit(repo)

    write(repo, GO_CONFIG, GO_LIMITS)
    write(repo, path, regular + "var _ = 1 // comment\n")
    write(
        repo,
        f"{GO_PROJECT}/generated.go",
        "// Code generated by a tool. DO NOT EDIT.\n" + regular * 3 + "//nolint\n",
    )
    assert check(repo, base, commit(repo)) == []

    write(repo, path, regular + "var _ = 1\nvar _ = 2\n")
    new_path = f"{GO_PROJECT}/new_{filename}"
    write(repo, new_path, regular + "var _ = 1\n")
    assert check(repo, base, commit(repo)) == [
        f"{path}: {limit + 2} code lines (ceiling {limit + 1})",
        f"{new_path}: {limit + 1} code lines (ceiling {limit})",
    ]


def test_go_suppressions_are_per_linter_and_project(repo: Path) -> None:
    path = f"{GO_PROJECT}/file.go"
    other = "factory/other"
    write(repo, f"{other}/go-lint-baselines.toml", GO_LIMITS)
    write(repo, path, "package example //nolint:errcheck\n")
    write(repo, f"{other}/file.go", "package other //nolint:revive\n")
    base = commit(repo)

    write(repo, GO_CONFIG, GO_LIMITS)
    write(repo, path, "package example //nolint:errcheck,revive\n//nolint\n")
    write(repo, f"{other}/file.go", "package other\n")
    assert check(repo, base, commit(repo)) == [
        f"{GO_PROJECT}: (bare) has 1 nolint suppressions (ceiling 0)",
        f"{GO_PROJECT}: revive has 1 nolint suppressions (ceiling 0)",
    ]


@pytest.mark.parametrize("invalid_limit", [None, True, "400", 0, -1])
def test_go_ceilings_require_positive_integers(invalid_limit: object) -> None:
    with pytest.raises(ValueError, match="max-module-lines must be a positive integer"):
        go_ceilings(
            {"max-module-lines": invalid_limit, "max-test-lines": 800}, GO_CONFIG
        )


def test_go_limits_cannot_increase_or_disappear(repo: Path) -> None:
    write(repo, GO_CONFIG, GO_LIMITS)
    base = commit(repo)
    write(repo, GO_CONFIG, GO_LIMITS.replace("400", "401"))
    assert check(repo, base, commit(repo)) == [
        f"{GO_CONFIG}: lint-baselines / max-module-lines grew from 400 to 401",
    ]

    write(repo, f"{GO_PROJECT}/file.go", "package example\n")
    (repo / GO_CONFIG).unlink()
    head = commit(repo)
    assert check(repo, base, head) == [f"{GO_CONFIG}: missing from {head}"]

    # Deleting the whole project is not a missing config.
    shutil.rmtree(repo / GO_PROJECT)
    assert check(repo, base, commit(repo)) == []


def test_go_suppressions_use_merge_base(repo: Path) -> None:
    path = f"{GO_PROJECT}/file.go"
    write(repo, GO_CONFIG, GO_LIMITS)
    write(repo, path, "package example\n")
    fork = commit(repo)
    write(repo, path, "package example //nolint:revive\n")
    base = commit(repo)
    git_output(repo, "checkout", "--detach", fork)
    write(repo, path, "package example\n//nolint:revive\n")
    assert check(repo, base, commit(repo)) == [
        f"{GO_PROJECT}: revive has 1 nolint suppressions (ceiling 0)",
    ]


def test_renamed_go_project_keeps_its_ceilings(repo: Path) -> None:
    write(repo, GO_CONFIG, GO_LIMITS)
    write(repo, f"{GO_PROJECT}/file.go", "package example //nolint:revive\n")
    base = commit(repo)
    git_output(repo, "mv", GO_PROJECT, "factory/renamed")
    assert check(repo, base, commit(repo)) == []

    write(repo, "factory/renamed/file.go", "package x //nolint:revive,errcheck\n")
    assert check(repo, base, commit(repo)) == [
        "factory/renamed: errcheck has 1 nolint suppressions (ceiling 0)",
    ]


def test_moving_only_the_config_reports_the_original_project(repo: Path) -> None:
    write(repo, GO_CONFIG, GO_LIMITS)
    write(repo, f"{GO_PROJECT}/file.go", "package example\n")
    base = commit(repo)
    (repo / "factory/renamed").mkdir()
    git_output(repo, "mv", GO_CONFIG, "factory/renamed/go-lint-baselines.toml")
    head = commit(repo)
    assert check(repo, base, head) == [f"{GO_CONFIG}: missing from {head}"]


def test_force_added_pr_draft_fails(repo: Path) -> None:
    draft = ".github/PULL_REQUEST_DRAFT.md"
    write(repo, ".gitignore", f"{draft}\n")
    base = commit(repo)
    write(repo, draft, "Draft body\n")
    git_output(repo, "add", "-f", draft)
    git_output(repo, "commit", "-qm", "force-add the draft")
    head = git_output(repo, "rev-parse", "HEAD").decode().strip()
    assert check(repo, base, head) == [f"{draft}: ignored draft file added"]


def test_pr_draft_already_in_base_is_not_new(repo: Path) -> None:
    draft = ".github/PULL_REQUEST_DRAFT.md"
    write(repo, draft, "Draft body\n")
    base = commit(repo)
    write(repo, draft, "Edited body\n")
    assert check(repo, base, commit(repo)) == []


def run_queue(
    repo: Path, mocker: MockerFixture, event: str, listing: str
) -> tuple[int, list[list[str]]]:
    """Run main() over a module that grew to 403 lines; return the `gh` calls."""
    configure(repo, "a -> b")
    path = f"{CLI}/src/issue.py"
    write(repo, path, "pass\n" * 398)
    base = commit(repo)
    write(repo, path, "pass\n" * 403)
    head = commit(repo)
    gh_calls: list[list[str]] = []
    git_run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run

    # Git runs for real; `gh` calls are recorded and list the given issues.
    def fake_run(
        args: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[bytes] | subprocess.CompletedProcess[str]:
        if args[0] != "gh":
            return git_run(args, **kwargs)
        gh_calls.append(args)
        return subprocess.CompletedProcess(args, 0, listing, "")

    mocker.patch.object(subprocess, "run", autospec=True, side_effect=fake_run)
    mocker.patch.dict(
        os.environ, BUILD_WORKSPACE_DIRECTORY=str(repo), GITHUB_EVENT_NAME=event
    )
    mocker.patch.dict(vars(sys), argv=["lint_baselines", base, head])
    return main(), gh_calls


def test_pull_request_over_ceiling_fails_without_filing(
    repo: Path, mocker: MockerFixture
) -> None:
    status, gh_calls = run_queue(repo, mocker, "pull_request", "[]")
    assert status == 1
    assert gh_calls == []


def test_queue_over_ceiling_passes_and_files_once(
    repo: Path, mocker: MockerFixture
) -> None:
    status, gh_calls = run_queue(repo, mocker, "merge_group", "[]")
    assert status == 0
    created = [call for call in gh_calls if "create" in call]
    assert len(created) == 1
    assert "chore: split factory/cli/src/issue.py" in created[0]
    body = created[0][created[0].index("--body") + 1]
    assert "403 code lines" in body
    assert "ceiling of 400" in body


def test_queue_over_ceiling_skips_an_open_issue(
    repo: Path, mocker: MockerFixture
) -> None:
    listing = '[{"title": "chore: split factory/cli/src/issue.py"}]'
    status, gh_calls = run_queue(repo, mocker, "merge_group", listing)
    assert status == 0
    assert not any("create" in call for call in gh_calls)


def test_queue_still_fails_on_other_growth(
    repo: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    configure(repo, "a -> b")
    base = commit(repo)
    configure(repo, "a -> c")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "merge_group")
    monkeypatch.setenv("BUILD_WORKSPACE_DIRECTORY", str(repo))
    mocker.patch.dict(vars(sys), argv=["lint_baselines", base, commit(repo)])
    assert main() == 1


DOUBLES = f"{CLI}/test_doubles_baseline.txt"


def test_ops_test_tree_baseline_rejects_new_imports(repo: Path) -> None:
    path = "ops/packages/tbhbops/test_tree_imports_baseline.txt"
    test = "ops/packages/tbhbops/tests/test_a.py"
    write(repo, test, "from .helper import old\n")
    write(repo, path, f"{test}: from .helper import old\n")
    base = commit(repo)
    write(repo, path, f"{test}: from .helper import new\n")
    assert check(repo, base, commit(repo)) == [
        f"{path}: new entry {test}: from .helper import new"
    ]


def test_doubles_baseline_refuses_new_and_stale_entries(repo: Path) -> None:
    write(repo, f"{CLI}/tests/test_old.py", "")
    write(repo, f"{CLI}/tests/test_gone.py", "")
    write(repo, DOUBLES, f"{CLI}/tests/test_old.py\n{CLI}/tests/test_gone.py\n")
    base = commit(repo)
    (repo / CLI / "tests/test_gone.py").unlink()
    write(repo, f"{CLI}/tests/test_new.py", "")
    write(
        repo,
        DOUBLES,
        f"{CLI}/tests/test_old.py\n{CLI}/tests/test_gone.py\n{CLI}/tests/test_new.py\n",
    )
    head = commit(repo)
    assert check(repo, base, head) == [
        f"{DOUBLES}: stale entry {CLI}/tests/test_gone.py",
        f"{DOUBLES}: new entry {CLI}/tests/test_new.py",
    ]


def test_doubles_baseline_may_shrink_and_start_empty(repo: Path) -> None:
    write(repo, f"{CLI}/tests/test_old.py", "")
    write(repo, DOUBLES, f"{CLI}/tests/test_old.py\n")
    base = commit(repo)
    write(repo, DOUBLES, "")
    assert check(repo, base, commit(repo)) == []


def test_instruction_budgets_integrated_with_lint_baselines(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    budget_cfg = ".github/agent-instruction-budgets.toml"
    write(repo, budget_cfg, 'default_bytes = 20\n\n[files]\n"AGENTS.md" = 10\n')
    write(repo, "AGENTS.md", "a" * 15)
    base = commit(repo)

    # Shrinking an over-budget instruction file passes.
    write(repo, "AGENTS.md", "a" * 14)
    assert check(repo, base, commit(repo)) == []

    # Growing past budget fails even under merge_group (not treated as split issue).
    write(repo, "AGENTS.md", "a" * 16)
    head = commit(repo)
    assert check(repo, base, head) == ["AGENTS.md: 16 bytes (budget 10 bytes)"]
    monkeypatch.setenv("GITHUB_EVENT_NAME", "merge_group")
    monkeypatch.setenv("BUILD_WORKSPACE_DIRECTORY", str(repo))
    monkeypatch.setattr(sys, "argv", ["lint_baselines", base, head])
    assert main() == 1
