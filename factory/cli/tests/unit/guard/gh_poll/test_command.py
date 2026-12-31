# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Exercise the GitHub polling hook's payload contracts."""

import io
import json
import re
import sys
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import run_stop_hook
from tbhbdev.content import review_commands as listed
from tbhbdev.guard import review_commands
from tbhbdev.guard.gh_poll import command as guard
from tbhbdev.guard.gh_poll.decision import POLL_REASON
from tbhbdev.guard.gh_poll.token import UNSET_REASON
from tbhbdev.guard.git_hooks import PUSH_REASON

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from pytest_mock import MockerFixture

TOKEN = "OP_SERVICE_" + "ACCOUNT_TOKEN"

# What a review run may and may not use.
ALLOWED = [
    "cat a.py | head -40; rg -n 'go test|bazel' docs 2>/dev/null",
    "git diff $(git merge-base origin/main HEAD) HEAD -- src 2>&1 | tail -5",
    'git show "$(git rev-parse HEAD)":a.py',
    "git -C repo --no-pager log --oneline -3",
    "for f in a b; do echo \"== $f\"; sed -n '1,20p' $f; done",
    'while read -r f; do wc -l "$f"; done < list',
    "if test -f a; then cat a; else echo none; fi",
    "git ls-files | xargs -n 1 -I {} grep -l x {}",
    "(cd a && cat b)",
    "git rev-list --count main..HEAD; git show-ref; git log -c -1",
    "2>/dev/null cat a; > b; >&2 echo x",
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
    "ls | xargs -n 1 -I {} node {}",
    "2>/dev/null pytest",
    "2> /dev/null env &>a pytest",
    "<<EOF pytest\nEOF",
    "find . -name a -exec rm {} +",
    "sed -i s/a/b/ a",
    "sed -ni p a",
    "git checkout main",
    "git diff --output=a",
    "rg --pre ./tool x",
    "sort -uo a a",
    "git -c core.pager=x log",
    "git",
    "gh pr merge 1",
    "gh api -X POST repos/o/r/issues",
    "gh api repos/o/r/issues -f title=x",
    "gh pr checks 1 --watch",
    "tbhbdev pr create",
    "cat a &\nruff check .",
    *(
        f"{program} {option} x"
        for program, options in listed.REFUSED_OPTIONS.items()
        for option in options
    ),
    "find . -name a -execdir rm {} +",
    "sed --in-place=.bak s/a/b/ a",
    "sort --output=a a",
    "rg --pre=./tool x",
    "tree -oa",
]


@pytest.mark.parametrize("agy", [False, True])
@pytest.mark.parametrize(
    ("command", "reason"),
    [("gh run list", POLL_REASON), (f"unset {TOKEN}", UNSET_REASON)],
)
def test_hook_contract(
    command: str,
    reason: str,
    *,
    agy: bool,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = (
        {"toolCall": {"args": {"CommandLine": command}}}
        if agy
        else {"tool_input": {"command": command}}
    )
    mocker.patch.dict(vars(sys), {"stdin": io.StringIO(json.dumps(payload))})
    assert guard.main() == 0
    output = json.loads(capsys.readouterr().out)
    if agy:
        assert output == {"decision": "deny", "reason": reason}
    else:
        assert output == {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }


@pytest.mark.parametrize(
    "payload",
    ["invalid", "[]", "{}", '{"tool_input":{"command":"true"}}', ""],
)
def test_hook_allows_unreadable_or_allowed_input(
    payload: str, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    mocker.patch.dict(vars(sys), {"stdin": io.StringIO(payload)})
    assert guard.main() == 0
    assert capsys.readouterr() == ("", "")


def test_hook_crashes_fail_open(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def crash(_text: str) -> None:
        raise RuntimeError

    mocker.patch.object(
        guard, "read_hook_stdin", autospec=True, return_value={"tool_input": {}}
    )
    mocker.patch.object(guard, "inspect", autospec=True, side_effect=crash)
    assert guard.main() == 0
    assert capsys.readouterr() == ("", "")


def test_deep_nesting_fails_open(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    command = "eval " * 5000 + "gh run list"
    payload = json.dumps({"tool_input": {"command": command}})
    mocker.patch.dict(vars(sys), {"stdin": io.StringIO(payload)})
    assert guard.main() == 0
    assert capsys.readouterr() == ("", "")


def test_poll_hook_denies_bypass(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = {"tool_input": {"command": "git commit --no-verify -m x"}}
    mocker.patch.dict(vars(sys), {"stdin": io.StringIO(json.dumps(payload))})
    assert guard.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_poll_hook_denies_force_push(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = {"tool_input": {"command": "git push --force origin topic"}}
    mocker.patch.dict(vars(sys), {"stdin": io.StringIO(json.dumps(payload))})
    assert guard.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert out["hookSpecificOutput"]["permissionDecisionReason"] == PUSH_REASON


@pytest.mark.parametrize(
    ("payload", "name"),
    [
        ({"tool_name": "Bash", "tool_input": {"command": "gh run list"}}, "Bash"),
        (
            {
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "gh run list"},
                }
            },
            "run_command",
        ),
    ],
)
def test_refusal_record_names_the_tool(
    payload: dict[str, object],
    name: str,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    monkeypatch.setenv("TBHB_TELEMETRY_ENDPOINT", "http://collector")
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    bodies: list[str] = []

    def stub(_endpoint: str | None, _keys: Mapping[str, str], body: str) -> None:
        bodies.append(body)

    mocker.patch("tbhbdev.run_telemetry.records.send", autospec=True, side_effect=stub)
    mocker.patch.dict(vars(sys), {"stdin": io.StringIO(json.dumps(payload))})
    assert guard.main() == 0
    assert [json.loads(body)["tool"] for body in bodies] == [name]


@pytest.mark.parametrize(
    ("command", "rule"),
    [
        ("gh run list", "gh-poll"),
        (f"unset {TOKEN}", "unset-service-token"),
        ("git push --force", "git-force-push"),
        ("git commit --no-verify", "git-hooks"),
    ],
)
def test_refusal_record_names_the_rule(
    command: str, rule: str, mocker: MockerFixture
) -> None:
    sent: list[tuple[str, str]] = []

    def stub(rule: str, _tool: str, hook: str) -> None:
        sent.append((rule, hook))

    mocker.patch(
        "tbhbdev.guard.gh_poll.command.send_refusal", autospec=True, side_effect=stub
    )
    payload = {"tool_name": "Bash", "tool_input": {"command": command}}
    mocker.patch.dict(vars(sys), {"stdin": io.StringIO(json.dumps(payload))})
    assert guard.main() == 0
    assert sent == [(rule, "guard-gh-poll")]


@pytest.mark.parametrize("text", ALLOWED)
def test_a_review_may_read(text: str) -> None:
    assert review_commands.refusal(text) is None


@pytest.mark.parametrize("text", REFUSED)
def test_a_review_may_run_nothing(text: str) -> None:
    refused = review_commands.refusal(text)
    assert refused is not None
    assert refused.rule == "review-command"


def afakt_refuses(text: str) -> bool:
    """Whether afakt's matching rules refuse a command with the review's list."""
    entries = {
        entry["command"]: entry.get("refused_options", [])
        for entry in listed.allowed_commands()
    }
    return any(
        words[0] not in entries
        or any(
            # One letter counts anywhere after one dash; `-exec` only whole.
            re.match(rf"-(?!-).*{option[1]}", word)
            if len(option) == 2
            else word == option
            or (option.startswith("--") and word.startswith(f"{option}="))
            for option in entries[words[0]]
            for word in words[1:]
        )
        for words in review_commands.commands(text)
    )


@pytest.mark.parametrize("text", REFUSED)
def test_afakt_refuses_what_a_review_may_not_run(text: str) -> None:
    assert afakt_refuses(text)


def test_afakt_gets_a_list_that_it_takes() -> None:
    entries = listed.allowed_commands()
    assert len(json.dumps(entries).encode()) < 8 * 1024
    assert {"command": "cat"} in entries
    assert {"command": "command -v"} in entries
    assert {"command": "tree", "refused_options": ["-o"]} in entries
    assert not {entry["command"] for entry in entries} & {"git", "gh", "tbhbdev"}
    assert not afakt_refuses("find . -name '*.py' | sed -n 1p | sort -u")


def test_the_reason_names_the_command_and_the_list() -> None:
    refused = review_commands.refusal("ls; bazel test //docs:all --config=x")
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
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    record = tmp_path / "example.commands.jsonl"
    context = {"profile": profile, "commands": str(record)}
    assert run_stop_hook.ENV == review_commands.RUN
    mocker.patch.dict("os.environ", {review_commands.RUN: json.dumps(context)})
    for text in ("cat a", "bazel test //..."):
        payload = (
            {"toolCall": {"name": "run_command", "args": {"CommandLine": text}}}
            if agy
            else {"tool_name": "Bash", "tool_input": {"command": text}}
        )
        mocker.patch.dict(vars(sys), {"stdin": io.StringIO(json.dumps(payload))})
        assert guard.main() == 0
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
    monkeypatch.delenv(review_commands.RUN, raising=False)
    assert review_commands.verdict("bazel test //...") is None
    monkeypatch.setenv(review_commands.RUN, '{"profile": "review"}')
    assert review_commands.verdict(" ") is None
    assert review_commands.verdict("bazel test //...") is not None


@pytest.mark.parametrize(
    "text", ["timeout 60 git status", "timeout 60 ls", "timeout 60"]
)
def test_a_review_may_not_run_timeout_as_before(text: str) -> None:
    assert review_commands.refusal(text) is not None
