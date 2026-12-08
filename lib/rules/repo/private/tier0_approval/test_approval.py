# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# cspell:ignore textconv Adraft

import json
import os
import runpy
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, call, patch  # noqa: TID251

import pytest

from repo.private.tier0_approval import __main__ as gate

HEAD, BASE, REPO = "a" * 40, "b" * 40, "example/wiki"
BOT = {"login": "tbhb-dev-auto-reviews[bot]"}
WRITER = {"login": "writer"}
REF = {"sha": HEAD, "ref": "draft", "repo": {"full_name": REPO}}
PULL = {
    "number": 5,
    "state": "open",
    "draft": False,
    "base": REF | {"sha": BASE, "ref": "main"},
    "head": REF,
    "labels": [{"name": "docs"}],
    "user": WRITER,
}
RUN: gate.Record = {
    "head_sha": HEAD,
    "conclusion": "success",
    "head_branch": "draft",
    "head_repository": REF["repo"],
    "actor": WRITER,
    "triggering_actor": WRITER,
}
COMMIT = {"author": None, "committer": WRITER}
ACTIVITY = [[{"activity_type": "branch_deletion"}]]
EVIDENCE = ([[PULL]], PULL, COMMIT, ACTIVITY, PULL, {"id": 1})
ENV = {
    "GITHUB_REPOSITORY": REPO,
    "APP_SLUG": "tbhb-dev-auto-reviews",
    "CHECK_WORKFLOWS": "CI:123",
    "MAX_FILES": "1",
    "DESIGN_PATHS": "docs/design/**",
    "DESIGN_GO_SHA": "",
    "TIER0_PATHS": "**/*.md",
    "DENY_PATHS": ".github/**",
    "MODE": "evaluate",
}
SUCCESS = {"head_sha": HEAD, "conclusion": "success"}
WORKFLOW_RUN = SUCCESS | {"workflow_id": 123, "check_suite_id": 3}
CHECK = SUCCESS | {"name": "CI", "check_suite": {"id": 3}}
ARTIFACT = Path("tier0-decision.json")


def test_path_globs() -> None:
    env = {
        "TIER0_PATHS": (
            "**/*.md\ndocs/**/*.md\ndocs/**/*.txt\nLICENSE\nLICENSE.md\nLICENSE.txt"
        ),
        "DENY_PATHS": (
            ".github/**\n**/CODEOWNERS\n**/AGENTS*.md\n**/CLAUDE*.md\n**/GEMINI.md\n"
            "**/.claude/**\n**/.agents/**\n**/.codex/**\n**/.cursor/**"
        ),
    }
    for path in ("README.md", "README.MD", "docs/guide/intro.md", "LICENSE"):
        assert gate.tier0_path(path, env), path
    for path in (
        "AGENTS.override.md",
        "CLAUDE.local.md",
        "GEMINI.md",
        "LICENSE.py",
        "sub/.claude/skills/x/SKILL.md",
        ".agents/skills/x/SKILL.md",
        ".codex/prompts/x.md",
        ".cursor/rules/x.md",
        ".github/copilot-instructions.md",
        ".GitHub/notes.md",
        "sub/CODEOWNERS",
    ):
        assert not gate.tier0_path(path, env), path
    # Give CODEOWNERS an allow match so this assertion depends on the deny rule.
    assert not gate.tier0_path(
        "sub/CODEOWNERS", env | {"TIER0_PATHS": env["TIER0_PATHS"] + "\n**/CODEOWNERS"}
    )


@pytest.mark.parametrize(
    "path", ["docs/../README.md", "docs/./README.md", r"docs\x.md"]
)
def test_invalid_relative_path(path: str) -> None:
    assert not gate.tier0_path(path, ENV)


def test_absolute_path() -> None:
    assert not gate.tier0_path("/docs/README.md", ENV | {"TIER0_PATHS": "/**"})


@pytest.mark.parametrize(
    ("runs", "checks"),
    [
        ([], [CHECK]),
        ([WORKFLOW_RUN | {"conclusion": "failure"}], [CHECK]),
        ([WORKFLOW_RUN | {"head_sha": BASE}], [CHECK]),
        ([WORKFLOW_RUN | {"workflow_id": 124}], [CHECK]),
        ([WORKFLOW_RUN], [CHECK | {"name": "other"}]),
        ([WORKFLOW_RUN], [CHECK | {"head_sha": BASE}]),
        ([WORKFLOW_RUN], [CHECK | {"check_suite": {"id": 4}}]),
        ([WORKFLOW_RUN], [CHECK | {"conclusion": "failure"}]),
        ([WORKFLOW_RUN], [CHECK | {"conclusion": "skipped"}]),
        ([WORKFLOW_RUN], [CHECK, CHECK]),
        ([WORKFLOW_RUN], []),
    ],
)
def test_unsuccessful_context(
    monkeypatch: pytest.MonkeyPatch,
    runs: list[gate.Record],
    checks: list[gate.Record],
) -> None:
    api = Mock(side_effect=[{"workflow_runs": runs}, [{"check_runs": checks}]])
    monkeypatch.setattr(gate, "api", api)
    assert not gate.context_pass(REPO, HEAD, "CI:123")


@pytest.mark.parametrize(
    "spec",
    [
        "",
        "  ",
        "CI",
        "CI:0",
        "CI:01",
        ":123",
        ":ci.yml",
        "CI:../ci.yml",
        "CI:..ci.yml",
        "CI:workflows/ci.yml",
        r"CI:workflows\ci.yml",
        "CI:ci.yml?x=1",
        "CI:ci.yml#ref",
        "CI:ci",
        "CI:.yml",
        "CI:",
    ],
)
def test_invalid_context(monkeypatch: pytest.MonkeyPatch, spec: str) -> None:
    api = Mock()
    monkeypatch.setattr(gate, "api", api)
    assert not gate.contexts_pass(REPO, HEAD, spec)
    api.assert_not_called()


@pytest.mark.parametrize(
    ("workflow", "ref"), [("ci.yml", ""), (".CI_build-2.0.yaml", "@refs/heads/main")]
)
def test_workflow_file_context(
    monkeypatch: pytest.MonkeyPatch, workflow: str, ref: str
) -> None:
    run = SUCCESS | {"path": f".github/workflows/{workflow}{ref}", "check_suite_id": 3}
    api = Mock(side_effect=[{"workflow_runs": [run]}, [{"check_runs": [CHECK]}]])
    monkeypatch.setattr(gate, "api", api)
    assert gate.context_pass(REPO, HEAD, f" CI : {workflow} ")
    assert api.call_args_list == [
        call(
            REPO,
            f"actions/workflows/{workflow}/runs",
            auth_env="ACTIONS_TOKEN",
            head_sha=HEAD,
            per_page="1",
        ),
        call(
            REPO, "check-suites/3/check-runs", "--paginate", "--slurp", check_name="CI"
        ),
    ]


@pytest.mark.parametrize(
    "run_fields",
    [
        {"path": "elsewhere/ci.yml"},
        {"path": ".github/workflows/other.yml"},
        {"path": None},
        {"head_sha": BASE},
        {"conclusion": "failure"},
    ],
)
def test_unsuccessful_workflow_file_context(
    monkeypatch: pytest.MonkeyPatch, run_fields: gate.Record
) -> None:
    run = (
        SUCCESS | {"path": ".github/workflows/ci.yml", "check_suite_id": 3} | run_fields
    )
    api = Mock(return_value={"workflow_runs": [run]})
    monkeypatch.setattr(gate, "api", api)
    assert not gate.context_pass(REPO, HEAD, "CI:ci.yml")
    api.assert_called_once()


def test_contexts(monkeypatch: pytest.MonkeyPatch) -> None:
    stage = CHECK | {"name": "CI: stage"}
    pages = [{"check_runs": [CHECK]}, {"check_runs": [stage]}]
    runs = {"workflow_runs": [WORKFLOW_RUN]}
    request = Mock(side_effect=map(json.dumps, (runs, pages, {"workflow_runs": []})))
    monkeypatch.setattr(gate.subprocess, "check_output", request)
    app_credential = "app-token"
    monkeypatch.setenv("GH_TOKEN", app_credential)
    monkeypatch.setenv("ACTIONS_TOKEN", "job-token")
    actions_env = os.environ | {"GH_TOKEN": "job-token"}
    assert not gate.contexts_pass(REPO, HEAD, " CI: stage : 123 \nOther:456")
    assert request.call_args_list == [
        call(
            (
                "gh",
                "api",
                f"repos/{REPO}/actions/workflows/123/runs?head_sha={HEAD}&per_page=1",
            ),
            encoding="utf-8",
            stderr=subprocess.PIPE,
            env=actions_env,
        ),
        call(
            (
                "gh",
                "api",
                f"repos/{REPO}/check-suites/3/check-runs?check_name=CI%3A+stage",
                "--paginate",
                "--slurp",
            ),
            encoding="utf-8",
            stderr=subprocess.PIPE,
            env=None,
        ),
        call(
            (
                "gh",
                "api",
                f"repos/{REPO}/actions/workflows/456/runs?head_sha={HEAD}&per_page=1",
            ),
            encoding="utf-8",
            stderr=subprocess.PIPE,
            env=actions_env,
        ),
    ]
    assert os.environ["GH_TOKEN"] == app_credential
    request.configure_mock(side_effect=map(json.dumps, (runs, pages)))
    assert gate.contexts_pass(REPO, HEAD, "CI: stage:123")


@pytest.mark.parametrize("token", [None, ""])
def test_missing_actions_token(
    monkeypatch: pytest.MonkeyPatch, token: str | None
) -> None:
    if token is None:
        monkeypatch.delenv("ACTIONS_TOKEN", raising=False)
    else:
        monkeypatch.setenv("ACTIONS_TOKEN", token)
    monkeypatch.setenv("GH_TOKEN", "app-token")
    request = Mock()
    monkeypatch.setattr(gate.subprocess, "check_output", request)
    with pytest.raises(gate.HoldError, match=r"^missing-actions-token$"):
        gate.context_pass(REPO, HEAD, "CI:123")
    request.assert_not_called()


@pytest.mark.parametrize(
    ("old", "new", "counts", "regular"),
    [
        ("100644", "000000", "0\t1", True),
        ("000000", "100644", "1\t0", True),
        ("120000", "000000", "0\t1", False),
        ("000000", "100755", "1\t0", False),
        ("100644", "160000", "0\t1", False),
        ("100644", "100644", "-\t1", False),
        ("100644", "100644", "1\t-", False),
    ],
)
def test_changed_paths(
    monkeypatch: pytest.MonkeyPatch, old: str, new: str, counts: str, regular: bool
) -> None:
    raw = f":{old} {new} 777 000 M\0old.md\0:000000 100644 000 777 A\0 new\tname.md\0"
    diff = f"{raw}{counts}\told.md\x001\t0\t new\tname.md\0"
    command = Mock(side_effect=["", "", diff])
    monkeypatch.setattr(gate, "command", command)
    assert gate.changed_paths(REPO, BASE, HEAD) == (
        ["old.md", " new\tname.md"],
        regular,
    )
    git = ("git", "-C", command.call_args.args[2])
    credentials = (
        "-c",
        "credential.helper=",
        "-c",
        "credential.helper=!gh auth git-credential",
    )
    flags = "--raw --numstat -z --no-renames --no-ext-diff --no-textconv"
    assert command.call_args_list == [
        call(*git, "init", "--bare", "--quiet"),
        call(
            *git,
            *credentials,
            "fetch",
            "--quiet",
            "--no-tags",
            f"https://github.com/{REPO}.git",
            BASE,
            HEAD,
        ),
        call(
            *git,
            "diff",
            *flags.split(),
            "--ignore-submodules=none",
            "--merge-base",
            BASE,
            HEAD,
            "--",
        ),
    ]


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Mock:
    request = Mock(side_effect=EVIDENCE)
    monkeypatch.setattr(gate, "api", request)
    monkeypatch.setattr(gate, "contexts_pass", Mock(return_value=True))
    monkeypatch.setattr(gate, "changed_paths", Mock(return_value=(["README.md"], True)))
    monkeypatch.setattr(gate, "commit_authors", Mock(return_value=["writer"]))
    monkeypatch.setattr(gate, "clean_merge_parent", Mock(return_value=None))
    return request


@pytest.mark.parametrize(
    "patch",
    [{"sha": BASE}, {"ref": "other"}, {"repo": {"full_name": "other/wiki"}}],
)
def test_find_pull(api: Mock, patch: gate.Record) -> None:
    api.configure_mock(side_effect=[[[PULL | {"head": REF | patch}]]])
    with pytest.raises(gate.HoldError, match=r"^no-unique-open-pr$"):
        gate.find_pull(REPO, RUN, HEAD)


@pytest.mark.parametrize(
    ("patch", "reason"),
    [
        ({"head_sha": "bad"}, "invalid-sha"),
        ({"conclusion": "failure"}, "ci-unsuccessful"),
        ({"actor": BOT}, "approver-is-pusher"),
        ({"triggering_actor": BOT}, "approver-is-pusher"),
    ],
)
def test_run(api: Mock, patch: gate.Record, reason: str) -> None:
    assert gate.decide(RUN | patch, ENV) == {
        "decision": "hold",
        "reason": reason,
        "head_sha": "" if reason == "invalid-sha" else HEAD,
        "pr": None,
        "files": 0,
        "tier": None,
        "tier_reason": "",
    }
    api.assert_not_called()


@pytest.mark.parametrize(
    ("index", "evidence", "reason"),
    [
        (0, [[PULL], [PULL]], "no-unique-open-pr"),
        (1, PULL | {"draft": True}, "not-eligible"),
        (2, COMMIT | {"author": BOT}, "approver-is-committer"),
        (2, COMMIT | {"committer": BOT}, "approver-is-committer"),
        (3, [[{"activity_type": "push"}]], "approver-is-pusher"),
        (4, PULL | {"head": REF | {"sha": BASE}}, "pr-changed"),
        (4, PULL | {"base": REF}, "pr-changed"),
        (4, PULL | {"state": "closed"}, "pr-changed"),
        (
            4,
            PULL | {"head": REF | {"repo": {"full_name": "fork/wiki"}}},
            "not-eligible",
        ),
        (4, PULL | {"labels": [{"name": "NO-AUTO-APPROVAL"}]}, "opted-out"),
        (4, PULL | {"user": BOT}, "approver-is-author"),
    ],
)
def test_evidence(api: Mock, index: int, evidence: object, reason: str) -> None:
    api.configure_mock(side_effect=(*EVIDENCE[:index], evidence))
    result = gate.decide(RUN, ENV | {"MODE": "enforce"})
    assert (result["decision"], result["reason"]) == ("hold", reason)
    assert api.call_count == index + 1


@pytest.mark.parametrize(
    ("changes", "overrides", "reason"),
    [
        (([], True), {}, "file-count"),
        ((["a.md", "b.md"], True), {}, "file-count"),
        ((["README.md"], False), {}, "unsupported-file"),
        ((["a.py"], True), {}, "path-outside-tier0"),
        ((["docs/DESIGN/x.md"], True), {}, "design-needs-go"),
        ((["docs/DESIGN/x.md"], True), {"DESIGN_GO_SHA": HEAD}, "tier0"),
        ((["README.md"], True), {"MODE": "bogus"}, "invalid-mode"),
    ],
)
def test_policy(
    api: Mock,
    monkeypatch: pytest.MonkeyPatch,
    changes: tuple[list[str], bool],
    overrides: dict[str, str],
    reason: str,
) -> None:
    diff = Mock(return_value=changes)
    monkeypatch.setattr(gate, "changed_paths", diff)
    result = gate.decide(RUN, ENV | overrides)
    diff.assert_called_once_with(REPO, BASE, HEAD)
    assert result["files"] == len(changes[0])
    assert (result["decision"], result["reason"]) == (
        "approve" if reason == "tier0" else "hold",
        reason,
    )
    assert api.call_count == 4


def test_failed_checks(api: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate, "contexts_pass", Mock(return_value=False))
    diff = Mock()
    monkeypatch.setattr(gate, "changed_paths", diff)
    assert gate.decide(RUN, ENV)["reason"] == "checks-unsuccessful"
    diff.assert_not_called()
    assert api.call_count == 4


def test_unexpected_approver(api: Mock) -> None:
    assert (
        gate.decide(RUN, ENV | {"APP_SLUG": "other"})["reason"] == "unexpected-approver"
    )
    api.assert_not_called()


def test_enforce(api: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    checks = Mock(return_value=True)
    monkeypatch.setattr(gate, "contexts_pass", checks)
    result = gate.decide(RUN, ENV | {"MODE": "enforce"})
    checks.assert_called_once_with(REPO, HEAD, ENV["CHECK_WORKFLOWS"])
    assert api.call_args_list == [
        call(
            REPO, "pulls", "--paginate", "--slurp", state="open", head="example:draft"
        ),
        call(REPO, "pulls/5"),
        call(REPO, f"commits/{HEAD}"),
        call(
            REPO,
            "activity",
            "--paginate",
            "--slurp",
            ref="refs/heads/draft",
            actor=BOT["login"],
        ),
        call(REPO, "pulls/5"),
        call(
            REPO,
            "pulls/5/reviews",
            "--method",
            "POST",
            "-f",
            f"commit_id={HEAD}",
            "-f",
            "event=APPROVE",
        ),
    ]
    assert result == {
        "decision": "approve",
        "reason": "tier0",
        "head_sha": HEAD,
        "pr": 5,
        "files": 1,
        "tier": 0,
        "tier_reason": "prose",
    }


@pytest.fixture
def files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Mock]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("GITHUB_OUTPUT", "output")
    Path("output").write_text("previous=value\n", encoding="utf-8")
    names = (str(ARTIFACT), "output", "event")
    spies = {name: Mock(wraps=Path(name)) for name in names}
    monkeypatch.setattr(gate, "Path", spies.__getitem__)
    return spies


def test_main(
    monkeypatch: pytest.MonkeyPatch,
    files: dict[str, Mock],
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("GITHUB_EVENT_PATH", "event")
    monkeypatch.setenv("APP_SLUG", ENV["APP_SLUG"])
    Path("event").write_text(json.dumps({"workflow_run": RUN}), encoding="utf-8")
    request = Mock(
        side_effect=[json.dumps([[PULL]]), subprocess.CalledProcessError(1, "gh")]
    )
    monkeypatch.setattr(gate.subprocess, "check_output", request)
    gate.main()
    endpoint = f"repos/{REPO}/pulls?state=open&head=example%3Adraft"
    assert request.call_args_list == [
        call(
            ("gh", "api", endpoint, "--paginate", "--slurp"),
            encoding="utf-8",
            stderr=subprocess.PIPE,
            env=None,
        ),
        call(
            ("gh", "api", f"repos/{REPO}/pulls/5?"),
            encoding="utf-8",
            stderr=subprocess.PIPE,
            env=None,
        ),
    ]
    artifact = ARTIFACT.read_text(encoding="utf-8")
    files["event"].read_text.assert_called_once_with(encoding="utf-8")
    files[str(ARTIFACT)].write_text.assert_called_once_with(artifact, encoding="utf-8")
    files["output"].open.assert_called_once_with("a", encoding="utf-8")
    assert json.loads(artifact) == {
        "decision": "hold",
        "reason": "evidence-or-command-failed",
        "head_sha": HEAD,
        "pr": 5,
        "files": 0,
        "tier": None,
        "tier_reason": "",
    }
    assert capsys.readouterr().out == artifact
    previous = "previous=value\ndecision=hold\nreason=evidence-or-command-failed\n"
    assert Path("output").read_text(encoding="utf-8") == (
        f"{previous}head_sha={HEAD}\ntier=None\ntier_reason=\n"
    )


@pytest.mark.parametrize("arguments", [(), ("merge",)])
def test_enforce_cli_only_reviews(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, arguments: tuple[str, ...]
) -> None:
    script = str(Path(__file__).with_name("__main__.py"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [script, *arguments])
    env = ENV | {
        "MODE": "enforce",
        "GITHUB_EVENT_PATH": "event",
        "GITHUB_OUTPUT": "output",
        "ACTIONS_TOKEN": "job-token",
    }
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    Path("event").write_text(json.dumps({"workflow_run": RUN}), encoding="utf-8")
    request = Mock(
        side_effect=[
            *map(json.dumps, EVIDENCE[:4]),
            json.dumps({"workflow_runs": [WORKFLOW_RUN]}),
            json.dumps([{"check_runs": [CHECK]}]),
            "",
            "",
            ":100644 100644 777 000 M\0README.md\x001\t0\tREADME.md\0",
            json.dumps([[{"author": WRITER}]]),
            *map(json.dumps, EVIDENCE[4:]),
        ]
    )
    monkeypatch.setattr(gate.subprocess, "check_output", request)
    with patch.object(Path, "open", autospec=True, side_effect=Path.open) as opened:
        runpy.run_path(script, run_name="__main__")

    gh_commands = [
        entry.args[0] for entry in request.call_args_list if entry.args[0][0] == "gh"
    ]
    assert all(args[:2] == ("gh", "api") for args in gh_commands)
    assert gh_commands[-1] == (
        "gh",
        "api",
        f"repos/{REPO}/pulls/5/reviews?",
        "--method",
        "POST",
        "-f",
        f"commit_id={HEAD}",
        "-f",
        "event=APPROVE",
    )
    opened_paths = {entry.args[0].name for entry in opened.call_args_list}
    assert "tier0-merge.json" not in opened_paths
    assert json.loads(ARTIFACT.read_text(encoding="utf-8"))["decision"] == "approve"


RENOVATE = "tbhb-dev-renovate[bot]"
TIER_ENV = ENV | {"TIER2_PATHS": "MODULE.bazel\n.github/**", "RENOVATE_LOGIN": RENOVATE}
LOCK = ["uv.lock", "MODULE.bazel.lock"]


@pytest.mark.parametrize(
    ("author", "commits"),
    [(RENOVATE, [RENOVATE]), ("writer", ["writer"]), (RENOVATE, [])],
)
@pytest.mark.parametrize("others", [[], ["README.md"]])
def test_tier2_path(author: str, commits: list[str], others: list[str]) -> None:
    paths = [*others, "MODULE.bazel"]
    assert gate.tier(paths, author, commits, TIER_ENV) == (2, "tier2-path")


def test_tier2_path_case_insensitive() -> None:
    assert gate.tier(["module.bazel"], "w", [], TIER_ENV) == (2, "tier2-path")


@pytest.mark.parametrize("paths", [LOCK, ["MODULE.bazel.lock"], ["a.md", "uv.lock"]])
@pytest.mark.parametrize("login", [RENOVATE, RENOVATE.upper()])
def test_renovate_tier(paths: list[str], login: str) -> None:
    assert gate.tier(paths, login, [RENOVATE, login], TIER_ENV) == (0, "renovate")


@pytest.mark.parametrize(
    "commits",
    [
        [RENOVATE, "writer"],  # A fix commit by someone else.
        [RENOVATE, "tbhb-dev"],  # A merge of main by the operator.
        [RENOVATE, "web-flow"],
        [RENOVATE, ""],  # An unlinked email.
    ],
)
def test_renovate_with_other_commit(commits: list[str]) -> None:
    assert gate.tier(LOCK, RENOVATE, commits, TIER_ENV) == (1, "default")
    assert gate.tier(["README.md"], RENOVATE, commits, TIER_ENV) == (0, "prose")


def test_renovate_with_no_commits() -> None:
    assert gate.tier(LOCK, RENOVATE, [], TIER_ENV) == (1, "default")
    assert gate.tier(["README.md"], RENOVATE, [], TIER_ENV) == (0, "prose")


def test_renovate_author_with_other_commit_author() -> None:
    # The bot authored every commit, but the PR author is someone else.
    assert gate.tier(LOCK, "writer", [RENOVATE], TIER_ENV) == (1, "default")


@pytest.mark.parametrize(
    "login", ["renovate-fan", f"someone-{RENOVATE}", "renovate", f"{RENOVATE}x", "x"]
)
def test_renovate_lookalike(login: str) -> None:
    assert gate.tier(LOCK, login, [login], TIER_ENV) == (1, "default")


@pytest.mark.parametrize("env", [ENV, ENV | {"RENOVATE_LOGIN": ""}])
def test_renovate_login_missing(env: dict[str, str]) -> None:
    assert gate.tier(LOCK, "", [""], env) == (1, "default")
    assert gate.tier(LOCK, "", [], env) == (1, "default")
    assert gate.tier(["a.md"], "", [""], env) == (0, "prose")


def test_tier2_paths_missing_matches_nothing() -> None:
    assert gate.tier(["MODULE.bazel"], "w", ["w"], ENV) == (1, "default")
    env = ENV | {"TIER2_PATHS": ""}
    assert gate.tier(["MODULE.bazel"], "w", ["w"], env) == (1, "default")


def test_prose_and_default() -> None:
    assert gate.tier(["README.md"], "writer", ["writer"], TIER_ENV) == (0, "prose")
    mixed = ["README.md", "a.py"]
    assert gate.tier(mixed, "writer", ["writer"], TIER_ENV) == (1, "default")
    assert gate.tier([".github/x.md"], "writer", ["writer"], ENV) == (1, "default")


def test_commit_authors(monkeypatch: pytest.MonkeyPatch) -> None:
    pages: list[list[gate.Record]] = [
        [{"author": {"login": RENOVATE}}, {"author": None}],
        [{"author": {"login": "writer"}}],
    ]
    request = Mock(return_value=pages)
    monkeypatch.setattr(gate, "api", request)
    assert gate.commit_authors(REPO, 5) == [RENOVATE, "", "writer"]
    request.assert_called_once_with(REPO, "pulls/5/commits", "--paginate", "--slurp")


@pytest.mark.parametrize(
    ("login", "changes", "expected"),
    [
        (WRITER["login"], (["README.md"], ["writer"]), (0, "prose", "tier0")),
        (
            WRITER["login"],
            (["MODULE.bazel"], ["writer"]),
            (2, "tier2-path", "path-outside-tier0"),
        ),
        (
            RENOVATE,
            (["uv.lock"], [RENOVATE]),
            (0, "renovate", "path-outside-tier0"),
        ),
        (
            RENOVATE,
            (["uv.lock"], [RENOVATE, "x"]),
            (1, "default", "path-outside-tier0"),
        ),
    ],
)
def test_evaluate_records_tier(
    api: Mock,
    monkeypatch: pytest.MonkeyPatch,
    login: str,
    changes: tuple[list[str], list[str]],
    expected: tuple[int, str, str],
) -> None:
    pull = PULL | {"user": {"login": login}}
    api.configure_mock(side_effect=(*EVIDENCE[:1], pull, *EVIDENCE[2:]))
    paths, authors = changes
    monkeypatch.setattr(gate, "changed_paths", Mock(return_value=(paths, True)))
    listing = Mock(return_value=authors)
    monkeypatch.setattr(gate, "commit_authors", listing)
    result = gate.decide(RUN, TIER_ENV)
    listing.assert_called_once_with(REPO, 5)
    assert (result["tier"], result["tier_reason"], result["reason"]) == expected
    assert result["decision"] == ("approve" if expected[2] == "tier0" else "hold")


def test_tier_unset_before_paths(api: Mock) -> None:
    api.configure_mock(side_effect=(*EVIDENCE[:2], COMMIT | {"author": BOT}))
    result = gate.decide(RUN, TIER_ENV)
    assert result["reason"] == "approver-is-committer"
    assert (result["tier"], result["tier_reason"]) == (None, "")
    gate.commit_authors.assert_not_called()  # type: ignore[attr-defined]


@pytest.mark.usefixtures("api")
def test_tier_recorded_on_file_count_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        gate, "changed_paths", Mock(return_value=(["a.md", "b.md"], True))
    )
    result = gate.decide(RUN, TIER_ENV)
    assert result["reason"] == "file-count"
    assert (result["tier"], result["tier_reason"]) == (0, "prose")


@pytest.mark.parametrize(
    "error",
    [
        subprocess.CalledProcessError(1, "gh"),
        subprocess.TimeoutExpired("gh", 5),
        json.JSONDecodeError("bad", "", 0),
        OSError("io"),
        KeyError("author"),
        TypeError("bad"),
    ],
)
def test_commits_unavailable_still_approves_prose(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    request = Mock(side_effect=(*EVIDENCE[:4], error))
    monkeypatch.setattr(gate, "api", request)
    monkeypatch.setattr(gate, "contexts_pass", Mock(return_value=True))
    monkeypatch.setattr(gate, "changed_paths", Mock(return_value=(["README.md"], True)))
    result = gate.decide(RUN, TIER_ENV)
    assert request.call_args_list[-1] == call(
        REPO, "pulls/5/commits", "--paginate", "--slurp"
    )
    assert (
        result["decision"],
        result["reason"],
        result["tier"],
        result["tier_reason"],
    ) == ("approve", "tier0", 0, "commits-unavailable")


@pytest.mark.parametrize(
    ("login", "paths", "expected"),
    [
        (RENOVATE, ["uv.lock"], (1, "commits-unavailable", "path-outside-tier0")),
        (
            WRITER["login"],
            ["MODULE.bazel"],
            (2, "commits-unavailable", "path-outside-tier0"),
        ),
    ],
)
def test_commits_unavailable_falls_back_to_paths(
    monkeypatch: pytest.MonkeyPatch,
    login: str,
    paths: list[str],
    expected: tuple[int, str, str],
) -> None:
    pull = PULL | {"user": {"login": login}}
    error = subprocess.CalledProcessError(1, "gh")
    request = Mock(side_effect=(*EVIDENCE[:1], pull, *EVIDENCE[2:4], error))
    monkeypatch.setattr(gate, "api", request)
    monkeypatch.setattr(gate, "contexts_pass", Mock(return_value=True))
    monkeypatch.setattr(gate, "changed_paths", Mock(return_value=(paths, True)))
    monkeypatch.setattr(gate, "clean_merge_parent", Mock(return_value=None))
    result = gate.decide(RUN, TIER_ENV)
    assert (result["tier"], result["tier_reason"], result["reason"]) == expected
    assert result["decision"] == "hold"


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], encoding="utf-8"
    ).strip()


def _commit_file(repo: Path, name: str, content: str, message: str) -> str:
    (repo / name).write_text(content, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def test_clean_merge_parent_identical_and_changed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    _git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    _git(tmp_path, "clone", str(remote), str(work))
    _git(work, "config", "user.email", "writer@example.com")
    _git(work, "config", "user.name", "Writer")

    _commit_file(work, "app.py", "print('v1')\n", "init")
    _git(work, "checkout", "-b", "feat")
    old_head = _commit_file(work, "feat.py", "x = 1\n", "feat change")

    _git(work, "checkout", "main")
    _commit_file(work, "other.py", "y = 2\n", "main advance")
    _git(work, "push", "origin", "main")

    _git(work, "checkout", "feat")
    _git(work, "merge", "--no-edit", "main")
    clean_head = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "origin", "feat")

    # Advance main further so base is ahead of the merged main commit.
    _git(work, "checkout", "main")
    latest_main = _commit_file(work, "other2.py", "z = 3\n", "main advance 2")
    _git(work, "push", "origin", "main")

    monkeypatch.setattr(gate, "repo_url", Mock(return_value=str(remote)))
    assert gate.clean_merge_parent(REPO, latest_main, clean_head) == old_head

    # An extra commit after the merge is not a merge commit.
    _git(work, "checkout", "feat")
    after_head = _commit_file(work, "feat.py", "x = 2\n", "extra commit")
    _git(work, "push", "origin", "feat")
    assert gate.clean_merge_parent(REPO, latest_main, after_head) is None

    # A merge that resolves a conflict is rejected.
    _git(work, "checkout", "-b", "conflict-feat", old_head)
    _commit_file(work, "shared.py", "side = 'feat'\n", "feat shared")
    _git(work, "checkout", "main")
    main_conflict = _commit_file(work, "shared.py", "side = 'main'\n", "main shared")
    _git(work, "push", "origin", "main")
    _git(work, "checkout", "conflict-feat")
    subprocess.run(
        ["git", "-C", str(work), "merge", "--no-commit", "main"],
        check=False,
        capture_output=True,
    )
    conflict_head = _commit_file(work, "shared.py", "side = 'both'\n", "resolve")
    _git(work, "push", "origin", "conflict-feat")
    assert gate.clean_merge_parent(REPO, main_conflict, conflict_head) is None

    # A clean merge with an evil-merge tree edit is rejected.
    _git(work, "checkout", "-b", "evil-feat", old_head)
    _git(work, "merge", "--no-edit", "main")
    (work / "feat.py").write_text("x = 999\n", encoding="utf-8")
    _git(work, "add", "feat.py")
    _git(work, "commit", "--amend", "--no-edit")
    evil_head = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "origin", "evil-feat")
    assert gate.clean_merge_parent(REPO, main_conflict, evil_head) is None

    # Merging a non-main branch is rejected.
    _git(work, "checkout", "-b", "side", old_head)
    _commit_file(work, "side.py", "s = 1\n", "side branch")
    _git(work, "checkout", "-b", "side-merge", old_head)
    _git(work, "merge", "--no-edit", "side")
    side_merge_head = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "origin", "side-merge")
    assert gate.clean_merge_parent(REPO, main_conflict, side_merge_head) is None


def test_clean_merge_parent_rejects_changed_range_diff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        gate,
        "command",
        Mock(
            side_effect=[
                "",
                "",
                f"{HEAD} {BASE} {'c' * 40}\n",
                "",
                f"{'d' * 40}\n",
                "1:  1111111 ! 1:  2222222 changed diff\n",
            ]
        ),
    )
    assert gate.clean_merge_parent(REPO, BASE, HEAD) is None


def _rev(
    rid: int,
    state: str,
    login: str = "tbhb-dev-agent-reviews[bot]",
    assoc: str = "NONE",
    commit: str = BASE,
) -> gate.Record:
    return {
        "id": rid,
        "state": state,
        "commit_id": commit,
        "user": {"login": login},
        "author_association": assoc,
    }


_OMIT = object()


def _dismissed(rid: int, state: str, commit: object = HEAD) -> list[list[gate.Record]]:
    dismissed: gate.Record = {"review_id": rid, "state": state}
    if commit is not _OMIT:
        dismissed["dismissal_commit_id"] = commit
    return [
        [
            {"event": "committed"},
            {"event": "review_dismissed", "dismissed_review": dismissed},
        ]
    ]


@pytest.mark.parametrize(
    ("reviews", "timeline", "expected"),
    [
        ([_rev(10, "APPROVED"), _rev(21, "COMMENTED")], None, True),
        ([_rev(11, "DISMISSED")], _dismissed(11, "approved", HEAD), True),
        ([_rev(11, "DISMISSED")], _dismissed(11, "approved", _OMIT), False),
        ([_rev(11, "DISMISSED")], _dismissed(11, "approved", None), False),
        ([_rev(11, "DISMISSED")], _dismissed(11, "approved", "c" * 40), False),
        ([_rev(11, "DISMISSED")], _dismissed(11, "approved", "bad"), False),
        ([_rev(11, "DISMISSED")], _dismissed(99, "approved", HEAD), False),
        ([_rev(12, "DISMISSED")], _dismissed(12, "changes_requested", HEAD), False),
        ([_rev(13, "APPROVED", login=BOT["login"])], None, True),
        ([_rev(14, "APPROVED", login="maintainer", assoc="OWNER")], None, True),
        ([_rev(15, "APPROVED", login=WRITER["login"], assoc="OWNER")], None, False),
        ([_rev(16, "APPROVED", login="stranger", assoc="NONE")], None, False),
        (
            [
                _rev(17, "APPROVED"),
                _rev(18, "CHANGES_REQUESTED", login="maintainer", assoc="MEMBER"),
            ],
            None,
            False,
        ),
        (
            [
                _rev(19, "APPROVED"),
                _rev(
                    20,
                    "CHANGES_REQUESTED",
                    login="maintainer",
                    assoc="MEMBER",
                    commit=HEAD,
                ),
            ],
            None,
            False,
        ),
    ],
)
def test_previous_head_approved(
    monkeypatch: pytest.MonkeyPatch,
    reviews: list[gate.Record],
    timeline: list[list[gate.Record]] | None,
    expected: bool,
) -> None:
    responses: list[object] = [[reviews]]
    if timeline is not None:
        responses.append(timeline)
    monkeypatch.setattr(gate, "api", Mock(side_effect=responses))
    assert gate.previous_head_approved(REPO, 5, BASE, HEAD, WRITER["login"]) is expected


def test_decide_clean_base_merge_enforce(
    api: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gate, "changed_paths", Mock(return_value=(["app.py"], True)))
    monkeypatch.setattr(gate, "clean_merge_parent", Mock(return_value=BASE))
    monkeypatch.setattr(gate, "previous_head_approved", Mock(return_value=True))
    result = gate.decide(RUN, ENV | {"MODE": "enforce"})
    assert result == {
        "decision": "approve",
        "reason": "clean-base-merge",
        "head_sha": HEAD,
        "pr": 5,
        "files": 1,
        "tier": 1,
        "tier_reason": "default",
    }
    assert api.call_args_list[-1] == call(
        REPO,
        "pulls/5/reviews",
        "--method",
        "POST",
        "-f",
        f"commit_id={HEAD}",
        "-f",
        "event=APPROVE",
    )


@pytest.mark.usefixtures("api")
def test_decide_clean_base_merge_falls_back_when_unapproved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gate, "changed_paths", Mock(return_value=(["app.py"], True)))
    monkeypatch.setattr(gate, "clean_merge_parent", Mock(return_value=BASE))
    monkeypatch.setattr(gate, "previous_head_approved", Mock(return_value=False))
    result = gate.decide(RUN, ENV | {"MODE": "enforce"})
    assert (result["decision"], result["reason"]) == ("hold", "path-outside-tier0")


def test_decide_clean_base_merge_holds_on_revoked_approval(
    api: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.configure_mock(
        side_effect=(
            *EVIDENCE[:4],
            [[_rev(11, "DISMISSED")]],
            _dismissed(11, "approved", _OMIT),
        )
    )
    monkeypatch.setattr(gate, "changed_paths", Mock(return_value=(["app.py"], True)))
    monkeypatch.setattr(gate, "clean_merge_parent", Mock(return_value=BASE))
    result = gate.decide(RUN, ENV | {"MODE": "enforce"})
    assert (result["decision"], result["reason"]) == ("hold", "path-outside-tier0")
    assert api.call_args_list[-2:] == [
        call(REPO, "pulls/5/reviews", "--paginate", "--slurp"),
        call(REPO, "issues/5/timeline", "--paginate", "--slurp"),
    ]
