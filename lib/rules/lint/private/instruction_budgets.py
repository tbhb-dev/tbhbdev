# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# ruff: noqa: INP001
"""Enforce byte budgets on agent instruction files."""

import os
import tomllib
from typing import TYPE_CHECKING, NamedTuple, cast

from lint.private.git_read import git_output

if TYPE_CHECKING:
    from pathlib import Path

CONFIG_PATH = ".github/agent-instruction-budgets.toml"
INSTRUCTION_FILES = frozenset({"AGENTS.md", "CLAUDE.md"})
DEFAULT_KEY = "default_bytes"
FILES_KEY = "files"


class _BudgetConfig(NamedTuple):
    default_bytes: int
    files: dict[str, int]

    def budget_for(self, path: str) -> int:
        return self.files.get(path, self.default_bytes)


def _positive_int(value: object, label: str) -> int:
    if type(value) is not int or value <= 0:
        msg = f"{CONFIG_PATH}: {label} must be a positive integer"
        raise ValueError(msg)
    return value


def _read_config(root: Path, revision: str) -> _BudgetConfig | None:
    if not git_output(
        root, "ls-tree", "-z", "--name-only", "--full-tree", revision, "--", CONFIG_PATH
    ):
        return None
    raw = git_output(root, "show", f"{revision}:{CONFIG_PATH}").decode("utf-8")
    doc: dict[str, object] = tomllib.loads(raw)
    unknown = set(doc) - {DEFAULT_KEY, FILES_KEY}
    if unknown:
        keys = ", ".join(sorted(unknown))
        msg = f"{CONFIG_PATH}: unknown keys: {keys}"
        raise ValueError(msg)
    default_bytes = _positive_int(doc.get(DEFAULT_KEY), DEFAULT_KEY)
    raw_files = doc.get(FILES_KEY, {})
    if type(raw_files) is not dict:
        msg = f"{CONFIG_PATH}: {FILES_KEY} must be a table"
        raise ValueError(msg)
    files_table = cast("dict[str, object]", raw_files)
    files = {
        path: _positive_int(limit, f"{FILES_KEY}.{path}")
        for path, limit in files_table.items()
    }
    return _BudgetConfig(default_bytes=default_bytes, files=files)


def _instruction_sizes(root: Path, revision: str) -> dict[str, int]:
    entries = git_output(root, "ls-tree", "-rzl", "--full-tree", revision)
    sizes: dict[str, int] = {}
    for entry in entries.split(b"\0")[:-1]:
        metadata, raw_path = entry.split(b"\t", 1)
        mode, _, _, size_bytes = metadata.split()
        if not mode.startswith(b"100"):
            continue
        path = os.fsdecode(raw_path)
        parts = path.split("/")
        if parts[-1] not in INSTRUCTION_FILES or "testdata" in parts:
            continue
        sizes[path] = int(size_bytes)
    return sizes


def check_instruction_budgets(root: Path, base: str, head: str) -> list[str]:
    """Fail when an instruction file grows past its byte budget or over-budget size."""
    base_config = _read_config(root, base)
    head_config = _read_config(root, head)
    if head_config is None:
        return (
            [f"{CONFIG_PATH}: missing from {head}"] if base_config is not None else []
        )
    base_sizes = _instruction_sizes(root, base)
    errors: list[str] = []
    for path, size in sorted(_instruction_sizes(root, head).items()):
        budget = head_config.budget_for(path)
        if base_config is not None:
            budget = min(budget, base_config.budget_for(path))
        ceiling = max(budget, base_sizes.get(path, 0))
        if size > ceiling:
            errors.append(f"{path}: {size} bytes (budget {budget} bytes)")
    return errors
