# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Tell the providers of a branch from its commits in a real clone."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import review_post
from tbhbdev.agent.model import Harness, Invalid
from tbhbdev.testing.builders.agent_host_example import commit, git

if TYPE_CHECKING:
    from pathlib import Path


def message(model: str) -> str:
    return f"fix: x\n\nGenerated-by: LLM harness=codex;model={model}"


def test_makers_leaves_out_what_main_holds(tmp_path: Path) -> None:
    git(tmp_path, "init", "--initial-branch=main")
    commit(tmp_path, "initial")
    git(tmp_path, "switch", "-c", "work")
    commit(tmp_path, message("openai:gpt"))
    git(tmp_path, "switch", "main")
    commit(tmp_path, "by hand, on main")
    git(tmp_path, "switch", "work")
    name = ("-c", "user.name=Example", "-c", "user.email=example@example.com")
    git(tmp_path, *name, "merge", "--no-ff", "main", "-m", message("anthropic:opus"))
    assert review_post.makers(tmp_path, "main", "work") == {"anthropic", "openai"}

    with pytest.raises(Invalid, match=r"no commit in work\.\.work"):
        review_post.makers(tmp_path, "work", "work")
    bad = commit(tmp_path, "by hand")
    with pytest.raises(Invalid, match=f"commit {bad} has no Generated-by"):
        review_post.makers(tmp_path, "main", "work")


@pytest.mark.parametrize(
    ("harness", "model", "expected"),
    [
        (Harness.CLAUDE, "claude-opus-5-5", "anthropic"),
        (Harness.CODEX, "gpt-6.2-sol", "openai"),
        (Harness.AGY, "gemini-3.8-flash-high", "gcp.gemini"),
        (Harness.AGY, "claude-opus-5-5-high", "anthropic"),
        (Harness.AGY, "unknown", None),
        (Harness.CODEX, "unknown", None),
        (Harness.CLAUDE, None, None),
    ],
)
def test_provider_of(harness: Harness, model: str | None, expected: str | None) -> None:
    assert review_post.provider_of(harness, model) == expected
