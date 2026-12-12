"""Exercise the prose linters' skip list and pre-commit hooks."""

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tbhbdev.testing.ci_workflow import WORKSPACE, as_list, mapping


@pytest.fixture
def prose_repo(tmp_path: Path) -> tuple[str, dict[str, str]]:
    imported_copy = "imported [guide].md"
    (tmp_path / imported_copy).write_text("A prose finding.\n")
    (tmp_path / "clean.md").write_text("Clean prose.\n")
    skip_list = tmp_path / ".github/prose-lint-debt.txt"
    skip_list.parent.mkdir()
    script = Path(".github/prose-lint.sh")
    (tmp_path / script).write_bytes((WORKSPACE / script).read_bytes())
    wrapper = Path("lib/rules/lint/cspell_advisory.py")
    source = WORKSPACE / wrapper
    if not source.is_file():
        source = Path(__file__).parents[2] / "cspell_advisory_fixture.py"
    (tmp_path / wrapper).parent.mkdir(parents=True)
    (tmp_path / wrapper).write_bytes(source.read_bytes())
    skip_list.write_text(f"# Example import\n\n{imported_copy}\n")

    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "--all"], cwd=tmp_path, check=True)

    fake_linter = r"""#!/bin/bash
for path in "$@"; do
    [[ $path == *.md ]] || continue
    printf '%s: %s\n' "${0##*/}" "$path"
    if grep -qF 'A prose finding.' "$path"; then
        if [[ ${0##*/} == cspell && -n ${CSPELL_TEST_ISSUE:-} ]]; then
            printf '%s:1:1 - %s\n' "$path" "$CSPELL_TEST_ISSUE"
        fi
        exit 1
    fi
done
"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ["vale", "cspell", "rumdl"]:
        tool = bin_dir / name
        tool.write_text(fake_linter)
        tool.chmod(0o755)

    # `bazel run [flags] LABEL -- ARGS` runs the linter named by the label.
    bazel = bin_dir / "bazel"
    bazel.write_text(
        """#!/bin/bash
[[ $1 == run ]] || exit 2
shift
while [[ $1 != -- && $1 != @*//:* && $1 != //:* ]]; do shift; done
name=${1##*:}
shift
[[ $name == vale_sync ]] && exit 0
[[ $1 == -- ]] && shift
exec "${0%/*}/$name" "$@"
"""
    )
    bazel.chmod(0o755)

    python = bin_dir / "python3"
    python.write_text(f'#!/bin/bash\nexec {shlex.quote(sys.executable)} "$@"\n')
    python.chmod(0o755)

    mise = bin_dir / "mise"
    mise.write_text(
        '#!/bin/bash\n[[ $1 == exec && $2 == -- ]] || exit 2\nshift 2\nexec "$@"\n'
    )
    mise.chmod(0o755)
    return imported_copy, {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}


@pytest.mark.parametrize("case", ["listed", "unlisted", "missing"])
def test_prose_skip_list(
    tmp_path: Path, prose_repo: tuple[str, dict[str, str]], case: str
) -> None:
    imported_copy, env = prose_repo
    skip_list = tmp_path / ".github/prose-lint-debt.txt"
    if case == "unlisted":
        skip_list.write_text("")
    if case == "missing":
        skip_list.write_text(f"{imported_copy}\nremoved.md\n")

    run = subprocess.run(
        ["bash", ".github/prose-lint.sh", "vale", imported_copy, "clean.md"],
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )

    if case == "listed":
        assert run.returncode == 0, run.stderr
        assert run.stdout.splitlines() == ["vale: clean.md"]
    elif case == "unlisted":
        assert run.returncode != 0
        assert f"vale: {imported_copy}" in run.stdout.splitlines()
    else:
        assert run.returncode != 0
        msg = "Prose skip list entry must name an existing Markdown file: removed.md"
        assert msg in run.stderr


def test_prose_test_tool_skips_listed_markdown(
    tmp_path: Path, prose_repo: tuple[str, dict[str, str]]
) -> None:
    imported_copy, env = prose_repo
    runfiles = tmp_path / "runfiles"
    (runfiles / "pin").mkdir(parents=True)
    tool = runfiles / "pin/tool"
    tool.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
    tool.chmod(0o755)
    cmd = ["bash", ".github/prose-lint.sh", "test-tool", "pin/tool", "--no-exit", "."]
    run = subprocess.run(
        cmd,
        cwd=tmp_path,
        env={**env, "RUNFILES_DIR": str(runfiles)},
        check=False,
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.splitlines() == ["./clean.md"]
    assert (tmp_path / imported_copy).exists()


def _pre_commit_config() -> dict[object, object]:
    path = WORKSPACE / ".pre-commit-config.yaml"
    config = mapping(yaml.safe_load(path.read_text()))
    assert config.get("files", "") == ""
    return config


@pytest.mark.parametrize(
    "path",
    [
        "lib/rules/e2e/smoke/testdata/proofs/cspell_bad/notes.md",
        "lib/rules/e2e/smoke/testdata/proofs/rumdl_bad/bad.md",
    ],
)
def test_prose_hooks_exclude_smoke_fixtures(path: str) -> None:
    exclude = _pre_commit_config()["exclude"]
    assert isinstance(exclude, str)
    assert re.search(exclude, path)


def _prose_hook(name: str) -> dict[object, object]:
    for repo in as_list(_pre_commit_config()["repos"]):
        for entry in as_list(mapping(repo)["hooks"]):
            hook = mapping(entry)
            if hook["id"] == name:
                return hook
    pytest.fail(f"Missing {name} hook")


@pytest.mark.parametrize(
    ("name", "issue", "status"),
    [("cspell", "", 1), ("cspell", "Unknown word (adrs)", 0), ("rumdl", "", 1)],
)
def test_prose_hook_checks_listed_markdown(
    tmp_path: Path,
    prose_repo: tuple[str, dict[str, str]],
    name: str,
    issue: str,
    status: int,
) -> None:
    imported_copy, env = prose_repo
    hook = _prose_hook(name)
    assert (
        hook.get("files", ""),
        hook.get("exclude", "^$"),
        hook.get("types"),
        hook.get("types_or", []),
        hook.get("exclude_types", []),
        hook.get("pass_filenames", True),
    ) == ("", "^$", ["markdown"], [], [], True)
    entry = hook["entry"]
    assert isinstance(entry, str)
    assert hook.get("args", []) == []
    run = subprocess.run(
        [*shlex.split(entry), imported_copy],
        cwd=tmp_path,
        env={**env, "CSPELL_TEST_ISSUE": issue},
        check=False,
        capture_output=True,
        text=True,
    )
    expected = [f"{name}: {imported_copy}"]
    if issue:
        expected.append(f"{imported_copy}:1:1 - {issue}")
        assert "1 unknown word found" in run.stderr
    assert run.stdout.splitlines() == expected, run.stderr
    assert run.returncode == status, run.stderr


def test_rumdl_hook_rejects_untracked_debt_without_files(
    tmp_path: Path, prose_repo: tuple[str, dict[str, str]]
) -> None:
    imported_copy, env = prose_repo
    hook = _prose_hook("rumdl")
    assert hook["always_run"] is True
    entry = hook["entry"]
    assert isinstance(entry, str)
    subprocess.run(
        ["git", "rm", "--cached", "--", imported_copy], cwd=tmp_path, check=True
    )
    run = subprocess.run(
        shlex.split(entry),
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert run.returncode != 0
    assert imported_copy in run.stderr
