# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""A review run reads files, Git and GitHub, and runs nothing else."""

import io
import json
import sys
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import run_stop_hook
from tbhbdev.guard import review_commands as guard
from tbhbdev.guard.gh_poll import command as hook

if TYPE_CHECKING:
    from pathlib import Path

ALLOWED = [
    "cat a.py | head -40; rg -n 'go test|bazel' docs 2>/dev/null",
    "git diff $(git merge-base origin/main HEAD) HEAD -- src 2>&1 | tail -5",
    'git show "$(git rev-parse HEAD)":a.py',
    "git -C repo --no-pager log --oneline -3",
    "for f in a b; do echo \"== $f\"; sed -n '1,20p' $f; done",
    'while read -r f; do wc -l "$f"; done < list',
    "if test -f a; then cat a; else echo none; fi",
    "git ls-files | xargs -n 1 grep -l x",
    "diff <(git show HEAD:a) <(cat a)",
    "echo $((1 + 2)) &>/dev/null",
    "cat > .git/tbhbdev-state/review-1.md <<'EOF'\nbazel test //...\nEOF",
    "command -v bazel",
    "bash -c 'cat a'",
    "gh pr checks 12 -R o/r && gh run view 3 --log-failed",
    "gh api repos/o/r/pulls/1 --jq .title",
    "tbhbdev review check 12",
    "find . -name '*.py' -newer a",
]

REFUSED = [
    "bazel test //...",
    "cd a && bazelisk test //docs:all",
    "cat a | python3 -",
    "echo $(go test ./...)",
    "cat <(node a.js)",
    "timeout 60 pytest",
    "env A=1 mise x go -- go vet",
    "bash check.sh",
    "bash -c 'make test'",
    "./tool --version",
    '"$GO" test ./...',
    "ls | xargs -n 1 node",
    "find . -name a -exec rm {} +",
    "sed -i s/a/b/ a",
    "sed -ni p a",
    "git checkout main",
    "git -c core.pager=x log",
    "git",
    "gh pr merge 1",
    "gh api -X POST repos/o/r/issues",
    "gh api repos/o/r/issues -f title=x",
    "gh pr checks 1 --watch",
    "tbhbdev pr create",
    "cat a &\nruff check .",
]


@pytest.mark.parametrize("text", ALLOWED)
def test_a_review_may_read(text: str) -> None:
    assert guard.refusal(text) is None


@pytest.mark.parametrize("text", REFUSED)
def test_a_review_may_run_nothing(text: str) -> None:
    refused = guard.refusal(text)
    assert refused is not None
    assert refused.rule == "review-command"


def test_the_reason_names_the_command_and_the_list() -> None:
    refused = guard.refusal("ls; bazel test //docs:all --config=x")
    assert refused is not None
    assert "`bazel test //docs:all` isn't on the list" in refused
    assert " cat " in refused
    assert "git blame|cat-file|diff" in refused


@pytest.mark.parametrize(
    ("profile", "agy"), [("review", False), ("review", True), ("build", False)]
)
def test_only_a_review_run_is_judged_and_recorded(
    profile: str,
    *,
    agy: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    record = tmp_path / "example.commands.jsonl"
    context = {"profile": profile, "commands": str(record)}
    assert run_stop_hook.ENV == guard.RUN
    monkeypatch.setenv(guard.RUN, json.dumps(context))
    for text in ("cat a", "bazel test //..."):
        payload = (
            {"toolCall": {"name": "run_command", "args": {"CommandLine": text}}}
            if agy
            else {"tool_name": "Bash", "tool_input": {"command": text}}
        )
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        assert hook.main() == 0
    printed = capsys.readouterr().out
    if profile == "build":
        assert not printed
        assert not record.exists()
        return
    output = json.loads(printed)
    decided = output if agy else output["hookSpecificOutput"]
    assert decided["decision" if agy else "permissionDecision"] == "deny"
    lines = [json.loads(line) for line in record.read_text().splitlines()]
    assert [(line["command"], line["refused"]) for line in lines] == [
        ("cat a", False),
        ("bazel test //...", True),
    ]


def test_outside_a_run_nothing_is_judged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(guard.RUN, raising=False)
    assert guard.verdict("bazel test //...") is None
    monkeypatch.setenv(guard.RUN, '{"profile": "review"}')
    assert guard.verdict(" ") is None
    assert guard.verdict("bazel test //...") is not None
