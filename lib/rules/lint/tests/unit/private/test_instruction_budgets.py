# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import subprocess
from typing import TYPE_CHECKING

import pytest

from lint.private import instruction_budgets

if TYPE_CHECKING:
    from pathlib import Path

CFG = ".github/agent-instruction-budgets.toml"


class _GitRepo:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._git("init", "-q")
        self._git("config", "commit.gpgsign", "false")

    def _git(self, *args: str) -> str:
        return subprocess.check_output(
            [
                "git",
                "-c",
                "user.name=Budget Test",
                "-c",
                "user.email=budget@example.invalid",
                *args,
            ],
            cwd=self.root,
            text=True,
        ).strip()

    def put(self, rel: str, body: str) -> None:
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")

    def drop(self, rel: str) -> None:
        (self.root / rel).unlink()

    def symlink(self, rel: str, destination: str) -> None:
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(destination)

    def snap(self, msg: str = "snap") -> str:
        self._git("add", "-A")
        self._git("commit", "-qm", msg)
        return self._git("rev-parse", "HEAD")


@pytest.fixture
def git_repo(tmp_path: Path) -> _GitRepo:
    return _GitRepo(tmp_path)


def test_no_config_anywhere_passes(git_repo: _GitRepo) -> None:
    git_repo.put("AGENTS.md", "x" * 1000)
    base = git_repo.snap("base")
    git_repo.put("AGENTS.md", "x" * 2000)
    head = git_repo.snap("head")
    assert (
        instruction_budgets.check_instruction_budgets(git_repo.root, base, head) == []
    )


def test_config_with_no_instruction_files_passes(git_repo: _GitRepo) -> None:
    git_repo.put("README.md", "hello\n")
    base = git_repo.snap("base")
    git_repo.put(CFG, "default_bytes = 10\n")
    head = git_repo.snap("head")
    assert (
        instruction_budgets.check_instruction_budgets(git_repo.root, base, head) == []
    )


def test_initial_adoption_with_existing_instruction_file(git_repo: _GitRepo) -> None:
    git_repo.put("AGENTS.md", "a" * 20)
    base = git_repo.snap("base")
    git_repo.put(CFG, "default_bytes = 10\n")
    assert (
        instruction_budgets.check_instruction_budgets(
            git_repo.root, base, git_repo.snap("adopt-ok")
        )
        == []
    )
    git_repo.put("AGENTS.md", "a" * 21)
    assert instruction_budgets.check_instruction_budgets(
        git_repo.root, base, git_repo.snap("adopt-grow")
    ) == ["AGENTS.md: 21 bytes (budget 10 bytes)"]


def test_per_file_and_default_budgets_enforced(git_repo: _GitRepo) -> None:
    git_repo.put(
        CFG,
        'default_bytes = 8\n\n[files]\n"AGENTS.md" = 12\n"CLAUDE.md" = 5\n',
    )
    git_repo.put("AGENTS.md", "a" * 12)
    git_repo.put("CLAUDE.md", "c" * 5)
    git_repo.put("docs/AGENTS.md", "d" * 8)
    git_repo.put("docs/CLAUDE.md", "e" * 8)
    git_repo.put("README.md", "r" * 500)
    git_repo.put("tests/testdata/AGENTS.md", "t" * 500)
    git_repo.symlink("linked/CLAUDE.md", "../CLAUDE.md")
    base = git_repo.snap("base")

    # Exact budget passes when files do not exceed their limit.
    git_repo.put("README.md", "r" * 600)
    assert (
        instruction_budgets.check_instruction_budgets(
            git_repo.root, base, git_repo.snap("ok")
        )
        == []
    )

    # Exceeding per-file and default budgets by 1 byte fails with file, size, budget.
    git_repo.put("AGENTS.md", "a" * 13)
    git_repo.put("CLAUDE.md", "c" * 6)
    git_repo.put("docs/AGENTS.md", "d" * 9)
    git_repo.put("docs/CLAUDE.md", "e" * 9)
    head = git_repo.snap("over")
    assert instruction_budgets.check_instruction_budgets(git_repo.root, base, head) == [
        "AGENTS.md: 13 bytes (budget 12 bytes)",
        "CLAUDE.md: 6 bytes (budget 5 bytes)",
        "docs/AGENTS.md: 9 bytes (budget 8 bytes)",
        "docs/CLAUDE.md: 9 bytes (budget 8 bytes)",
    ]


def test_over_budget_file_shrink_unchanged_grow_and_delete(git_repo: _GitRepo) -> None:
    git_repo.put(CFG, 'default_bytes = 10\n\n[files]\n"AGENTS.md" = 10\n')
    git_repo.put("AGENTS.md", "x" * 20)
    git_repo.put("sub/CLAUDE.md", "y" * 15)
    base = git_repo.snap("base")

    # Shrinking while still over budget passes; unchanged passes.
    git_repo.put("AGENTS.md", "x" * 19)
    assert (
        instruction_budgets.check_instruction_budgets(
            git_repo.root, base, git_repo.snap("shrink")
        )
        == []
    )

    # Growing an already over-budget file fails.
    git_repo.put("AGENTS.md", "x" * 21)
    assert instruction_budgets.check_instruction_budgets(
        git_repo.root, base, git_repo.snap("grow")
    ) == ["AGENTS.md: 21 bytes (budget 10 bytes)"]

    # Deleting an over-budget file passes.
    git_repo.drop("AGENTS.md")
    git_repo.drop("sub/CLAUDE.md")
    assert (
        instruction_budgets.check_instruction_budgets(
            git_repo.root, base, git_repo.snap("drop")
        )
        == []
    )


def test_config_deletion_and_same_pr_budget_bump_fail(git_repo: _GitRepo) -> None:
    git_repo.put(CFG, 'default_bytes = 10\n\n[files]\n"AGENTS.md" = 10\n')
    git_repo.put("AGENTS.md", "a" * 10)
    base = git_repo.snap("base")

    # Deleting config fails.
    git_repo.drop(CFG)
    deleted_head = git_repo.snap("drop-cfg")
    assert instruction_budgets.check_instruction_budgets(
        git_repo.root, base, deleted_head
    ) == [f"{CFG}: missing from {deleted_head}"]

    # Raising budget without growing the file passes.
    git_repo.put(CFG, 'default_bytes = 10\n\n[files]\n"AGENTS.md" = 20\n')
    assert (
        instruction_budgets.check_instruction_budgets(
            git_repo.root, base, git_repo.snap("raise-only")
        )
        == []
    )

    # Raising budget AND growing the file in the same change fails against base budget.
    git_repo.put("AGENTS.md", "a" * 15)
    assert instruction_budgets.check_instruction_budgets(
        git_repo.root, base, git_repo.snap("raise-and-grow")
    ) == ["AGENTS.md: 15 bytes (budget 10 bytes)"]


def test_lowering_budget_below_existing_file_size(git_repo: _GitRepo) -> None:
    git_repo.put(CFG, 'default_bytes = 20\n\n[files]\n"AGENTS.md" = 20\n')
    git_repo.put("AGENTS.md", "a" * 15)
    base = git_repo.snap("base")

    # Lowering budget without growing file passes.
    git_repo.put(CFG, 'default_bytes = 20\n\n[files]\n"AGENTS.md" = 10\n')
    assert (
        instruction_budgets.check_instruction_budgets(
            git_repo.root, base, git_repo.snap("lower-only")
        )
        == []
    )

    # Growing past the lowered budget fails with the lowered budget.
    git_repo.put("AGENTS.md", "a" * 16)
    assert instruction_budgets.check_instruction_budgets(
        git_repo.root, base, git_repo.snap("lower-and-grow")
    ) == ["AGENTS.md: 16 bytes (budget 10 bytes)"]


@pytest.mark.parametrize(
    ("bad_toml", "pattern"),
    [
        ("", r"default_bytes must be a positive integer"),
        ("default_bytes = 0\n", r"default_bytes must be a positive integer"),
        ("default_bytes = -5\n", r"default_bytes must be a positive integer"),
        ("default_bytes = true\n", r"default_bytes must be a positive integer"),
        ('default_bytes = "100"\n', r"default_bytes must be a positive integer"),
        ('default_bytes = 10\nfiles = "not-a-table"\n', r"files must be a table"),
        (
            'default_bytes = 10\n\n[files]\n"AGENTS.md" = 0\n',
            r"files\.AGENTS\.md must be a positive integer",
        ),
        (
            'default_bytes = 10\n\n[files]\n"AGENTS.md" = false\n',
            r"files\.AGENTS\.md must be a positive integer",
        ),
        (
            'default_bytes = 10\n\n[files]\n"AGENTS.md" = "10"\n',
            r"files\.AGENTS\.md must be a positive integer",
        ),
        ("default_bytes = 10\nextra = 1\n", r"unknown keys: extra"),
        ("default_bytes = [\n", r"Invalid value"),
    ],
)
def test_invalid_config_raises_value_error(
    git_repo: _GitRepo, bad_toml: str, pattern: str
) -> None:
    git_repo.put("AGENTS.md", "hi\n")
    base = git_repo.snap("base")
    git_repo.put(CFG, bad_toml)
    head = git_repo.snap("bad")
    with pytest.raises(ValueError, match=pattern):
        instruction_budgets.check_instruction_budgets(git_repo.root, base, head)
