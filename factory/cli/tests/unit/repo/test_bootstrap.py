# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for tbhbdev repo bootstrap, with gh faked at subprocess.run."""

import argparse
import json
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

import tbhbdev.repo.bootstrap as rb
from tbhbdev.repo import settings as rs
from tbhbdev.testing.builders.repo_settings_example import DEFAULTS, EXAMPLE
from tbhbdev.testing.files import read_jsonl

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbdev.testing.fakes.plugins import Installed

REPO = "example-org/example-repo"
CONFIG = EXAMPLE
# Settings that already match CONFIG for REPO.
GOOD = {**DEFAULTS, "has_issues": True}
# What GitHub gives a new repository, with fields the command must never send.
FRESH = {
    "allow_squash_merge": True,
    "allow_merge_commit": True,
    "allow_rebase_merge": True,
    "squash_merge_commit_title": "COMMIT_OR_PR_TITLE",
    "squash_merge_commit_message": "COMMIT_MESSAGES",
    "delete_branch_on_merge": False,
    "has_issues": True,
    "has_wiki": True,
    "has_projects": True,
}
NOW = datetime(2026, 11, 9, 13, 30, 5, tzinfo=UTC)
PROG = "tbhbdev repo"
NOT_FOUND = "gh: Not Found (HTTP 404)\n"


@dataclass
class Call:
    argv: list[str]
    stdin: str
    env: dict[str, str]
    kwargs: dict[str, object]

    @property
    def method(self) -> str:
        return self.argv[3]

    @property
    def path(self) -> str:
        return self.argv[4]


@dataclass
class FakeGh:
    """gh api over a dict of repositories; it records every call."""

    repos: dict[str, dict[str, object]] = field(default_factory=dict)
    # Keys a PATCH silently ignores, as GitHub does on some plans.
    ignored: tuple[str, ...] = ()
    # (method, path) -> (exit code, stderr) for calls that fail.
    fail: dict[tuple[str, str], tuple[int, str]] = field(default_factory=dict)
    stdout: dict[tuple[str, str], str] = field(default_factory=dict)
    # GET number (from 1) -> (exit code, stderr) for a GET that fails.
    fail_get: dict[int, tuple[int, str]] = field(default_factory=dict)
    calls: list[Call] = field(default_factory=list)

    def of(self, method: str) -> list[Call]:
        return [call for call in self.calls if call.method == method]

    def __call__(
        self, argv: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        env = kwargs["env"]
        assert isinstance(env, dict)
        stdin = kwargs["input"]
        assert isinstance(stdin, str)
        call = Call(list(argv), stdin, dict(env), kwargs)
        self.calls.append(call)
        key = (call.method, call.path)
        if call.method == "GET":
            number = len(self.of("GET"))
            if number in self.fail_get:
                code, err = self.fail_get[number]
                return subprocess.CompletedProcess(argv, code, "", err)
        if key in self.fail:
            code, err = self.fail[key]
            return subprocess.CompletedProcess(argv, code, "", err)
        if key in self.stdout:
            return subprocess.CompletedProcess(argv, 0, self.stdout[key], "")
        name = call.path.removeprefix("repos/")
        if call.method != "POST" and name not in self.repos:
            return subprocess.CompletedProcess(argv, 1, "", NOT_FOUND)
        return subprocess.CompletedProcess(argv, 0, self.reply(call), "")

    def reply(self, call: Call) -> str:
        if call.method == "POST":
            body = json.loads(call.stdin)
            org = call.path.split("/")[1]
            self.repos[f"{org}/{body['name']}"] = {
                **FRESH,
                "name": body["name"],
                "visibility": body["visibility"],
                "private": body["visibility"] == "private",
                "default_branch": "main",
            }
            return "{}"
        name = call.path.removeprefix("repos/")
        if call.method == "PATCH":
            body = json.loads(call.stdin)
            self.repos[name].update(
                {k: v for k, v in body.items() if k not in self.ignored}
            )
        return json.dumps(self.repos[name])


def existing(**changes: object) -> dict[str, object]:
    return {
        **GOOD,
        "name": "example-repo",
        "visibility": "private",
        "private": True,
        "default_branch": "main",
        **changes,
    }


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setattr(rb, "now", lambda: NOW)
    return tmp_path


@pytest.fixture
def plugin(installed: Installed) -> None:
    installed.stub("example-plugin", files={rs.CONFIG_FILE: CONFIG})


def gh_for(monkeypatch: pytest.MonkeyPatch, **kwargs: object) -> FakeGh:
    fake = FakeGh(**kwargs)  # type: ignore[arg-type]
    monkeypatch.setattr(subprocess, "run", fake)
    return fake


def log_lines(home: Path) -> list[dict[str, object]]:
    path = home / ".local" / "state" / "tbhbdev" / "repo-bootstrap.jsonl"
    if not path.exists():
        return []
    return read_jsonl(path)


def run(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    code = rb.main([*args], prog=PROG)
    out, err = capsys.readouterr()
    return code, out, err


# ------------------------------------------------------------------ config


def test_no_plugin_config_fails_closed_before_any_call(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = gh_for(monkeypatch)
    code, out, err = run(capsys, "bootstrap", REPO)
    assert (code, out) == (1, "")
    assert err == (
        f"{PROG}: no installed plugin supplies the config file repo-settings.toml\n"
    )
    assert fake.calls == []
    assert log_lines(home) == []


def test_a_plugin_that_supplies_nothing_for_it_fails_closed(
    installed: Installed,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    installed.stub("example-plugin", files={"other.toml": CONFIG})
    fake = gh_for(monkeypatch)
    code, _, err = run(capsys, "bootstrap", REPO)
    assert code == 1
    assert "repo-settings.toml" in err
    assert fake.calls == []


def test_an_invalid_config_names_the_file_and_key_and_calls_nothing(
    installed: Installed,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    text = '[defaults]\nvisibility = "public"\n'
    installed.stub("example-plugin", files={rs.CONFIG_FILE: text})
    fake = gh_for(monkeypatch)
    code, out, err = run(capsys, "bootstrap", REPO)
    assert (code, out) == (1, "")
    assert err.startswith(f"{PROG}: repo-settings.toml: [defaults] visibility is not ")
    assert err.count("\n") == 1
    assert fake.calls == []


def test_two_plugins_supplying_it_is_an_error(
    installed: Installed,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    installed.stub("one", files={rs.CONFIG_FILE: CONFIG})
    installed.stub("two", files={rs.CONFIG_FILE: CONFIG})
    fake = gh_for(monkeypatch)
    code, _, err = run(capsys, "bootstrap", REPO)
    assert code == 1
    assert err == f"{PROG}: plugins 'one', 'two' each supply repo-settings.toml\n"
    assert fake.calls == []


# ---------------------------------------------------------------- bootstrap


@pytest.mark.usefixtures("plugin")
def test_up_to_date_prints_it_and_makes_one_get_and_no_log(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = gh_for(monkeypatch, repos={REPO: existing()})
    code, out, err = run(capsys, "bootstrap", REPO)
    assert (code, out, err) == (0, f"{REPO}: up to date\n", "")
    assert [(c.method, c.path) for c in fake.calls] == [("GET", f"repos/{REPO}")]
    assert log_lines(home) == []
    assert not (home / ".local").exists()


@pytest.mark.usefixtures("plugin")
def test_changes_are_sent_as_one_patch_of_the_differing_keys_then_verified(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    drifted = existing(
        allow_merge_commit=True, has_wiki=True, delete_branch_on_merge=False
    )
    fake = gh_for(monkeypatch, repos={REPO: drifted})
    code, out, err = run(capsys, "bootstrap", REPO)
    assert (code, err) == (0, "")
    assert out == (
        f"{REPO}: updated\n"
        "allow_merge_commit: true -> false\n"
        "delete_branch_on_merge: false -> true\n"
        "has_wiki: true -> false\n"
        "3 changes\n"
    )
    assert [(c.method, c.path) for c in fake.calls] == [
        ("GET", f"repos/{REPO}"),
        ("PATCH", f"repos/{REPO}"),
        ("GET", f"repos/{REPO}"),
    ]
    patch = fake.of("PATCH")[0]
    assert json.loads(patch.stdin) == {
        "allow_merge_commit": False,
        "delete_branch_on_merge": True,
        "has_wiki": False,
    }
    assert patch.argv == [
        "gh",
        "api",
        "--method",
        "PATCH",
        f"repos/{REPO}",
        "--input",
        "-",
    ]
    assert log_lines(home) == [
        {
            "v": 1,
            "ts": "2026-11-09T13:30:05Z",
            "repo": REPO,
            "created": False,
            "changed": {
                "allow_merge_commit": [True, False],
                "delete_branch_on_merge": [False, True],
                "has_wiki": [True, False],
            },
            "verified": True,
        }
    ]


@pytest.mark.usefixtures("plugin")
def test_the_repos_table_wins_over_the_defaults(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    other = "example-org/other"
    fake = gh_for(
        monkeypatch,
        repos={REPO: existing(has_issues=False), other: existing(has_issues=True)},
    )
    assert run(capsys, "bootstrap", REPO)[0] == 0
    assert json.loads(fake.of("PATCH")[0].stdin) == {"has_issues": True}
    assert run(capsys, "bootstrap", other)[0] == 0
    assert json.loads(fake.of("PATCH")[1].stdin) == {"has_issues": False}


@pytest.mark.usefixtures("plugin")
def test_a_changed_squash_message_sends_its_title_too(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = gh_for(
        monkeypatch,
        repos={REPO: existing(squash_merge_commit_message="PR_BODY")},
    )
    assert run(capsys, "bootstrap", REPO)[0] == 0
    assert json.loads(fake.of("PATCH")[0].stdin) == {
        "squash_merge_commit_title": "PR_TITLE",
        "squash_merge_commit_message": "BLANK",
    }
    assert list(log_lines(home)[0]["changed"]) == ["squash_merge_commit_message"]  # type: ignore[call-overload]


@pytest.mark.usefixtures("plugin")
def test_a_key_the_reply_lacks_is_sent(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = existing()
    del repo["has_wiki"]
    fake = gh_for(monkeypatch, repos={REPO: repo})
    assert run(capsys, "bootstrap", REPO)[0] == 0
    assert json.loads(fake.of("PATCH")[0].stdin) == {"has_wiki": False}
    assert log_lines(home)[0]["changed"] == {"has_wiki": [None, False]}


@pytest.mark.usefixtures("plugin")
def test_a_key_that_does_not_hold_exits_1_names_it_and_logs_it_unverified(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = gh_for(
        monkeypatch,
        repos={REPO: existing(has_wiki=True, has_projects=True)},
        ignored=("has_projects",),
    )
    code, out, err = run(capsys, "bootstrap", REPO)
    assert (code, out) == (1, "")
    assert err == f"{PROG}: {REPO}: still differs after the update: has_projects\n"
    assert len(fake.of("PATCH")) == 1
    assert len(fake.of("GET")) == 2
    entry = log_lines(home)[0]
    assert entry["verified"] is False
    assert entry["changed"] == {
        "has_wiki": [True, False],
        "has_projects": [True, False],
    }


@pytest.mark.usefixtures("plugin")
def test_a_failed_patch_exits_1_and_logs_nothing(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gh_for(
        monkeypatch,
        repos={REPO: existing(has_wiki=True)},
        fail={("PATCH", f"repos/{REPO}"): (1, "gh: Forbidden (HTTP 403)\n")},
    )
    code, out, err = run(capsys, "bootstrap", REPO)
    assert (code, out) == (1, "")
    assert err == (
        f"{PROG}: gh api PATCH repos/{REPO} failed (exit 1): gh: Forbidden (HTTP 403)\n"
    )
    assert log_lines(home) == []


@pytest.mark.usefixtures("plugin")
def test_a_failed_verifying_read_exits_1(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = gh_for(monkeypatch, repos={REPO: existing(has_wiki=True)})
    real = fake.__call__
    seen: list[str] = []

    def second_get_fails(
        argv: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        seen.append(argv[3])
        if seen.count("GET") == 2:
            return subprocess.CompletedProcess(
                argv, 1, "", "gh: Bad Gateway (HTTP 502)\n"
            )
        return real(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", second_get_fails)
    code, _, err = run(capsys, "bootstrap", REPO)
    assert code == 1
    assert "HTTP 502" in err
    assert log_lines(home) == []


# ------------------------------------------------------------------ dry run


@pytest.mark.usefixtures("plugin")
def test_dry_run_prints_before_and_after_and_only_reads(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = gh_for(monkeypatch, repos={REPO: existing(has_wiki=True, has_issues=False)})
    code, out, err = run(capsys, "bootstrap", "--dry-run", REPO)
    assert (code, err) == (0, "")
    assert out == "has_issues: false -> true\nhas_wiki: true -> false\n2 changes\n"
    assert [(c.method, c.path) for c in fake.calls] == [("GET", f"repos/{REPO}")]
    assert not (home / ".local").exists()


@pytest.mark.usefixtures("plugin")
def test_dry_run_with_nothing_to_change(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gh_for(monkeypatch, repos={REPO: existing()})
    assert run(capsys, "bootstrap", "--dry-run", REPO) == (0, "0 changes\n", "")


# -------------------------------------------------------------- the command


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["bootstrap"],
        ["bootstrap", "nope"],
        ["bootstrap", "a/b/c"],
        ["bootstrap", "example-org/."],
        ["bootstrap", "example-org/.."],
        ["bootstrap", ".example-org/repo"],
        ["bootstrap", "example-org/repo?"],
        ["bootstrap", "example-org/repo#frag"],
        ["bootstrap", "example-org/repo%2e"],
        ["bootstrap", "example-org/re po"],
        ["bootstrap", "example-org/repo\n"],
        ["bootstrap", "example?org/repo"],
        ["bootstrap", "example#org/repo"],
        ["bootstrap", "example%org/repo"],
        ["bootstrap", "example org/repo"],
        ["bootstrap", "example\norg/repo"],
        ["bootstrap", REPO, "--create"],
        ["bootstrap", REPO, "--private"],
        ["bootstrap", REPO, "--public"],
        ["bootstrap", REPO, "--create", "--private", "--public"],
        ["bootstrap", REPO, "--unknown"],
        ["other", REPO],
    ],
)
def test_usage_errors_exit_2_and_call_nothing(
    args: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = gh_for(monkeypatch)
    with pytest.raises(SystemExit) as caught:
        rb.main(args, prog=PROG)
    assert caught.value.code == 2
    assert capsys.readouterr().err.startswith(f"usage: {PROG}")
    assert fake.calls == []


def test_the_visibility_rules_are_messages(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        rb.main(["bootstrap", REPO, "--create"], prog=PROG)
    assert f"{PROG}: error: --create requires --private or --public\n" in (
        capsys.readouterr().err
    )
    with pytest.raises(SystemExit):
        rb.main(["bootstrap", REPO, "--public"], prog=PROG)
    assert f"{PROG}: error: --private and --public require --create\n" in (
        capsys.readouterr().err
    )


def test_bootstrap_requires_plugin_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = gh_for(monkeypatch)
    assert rb.main(["bootstrap", REPO], prog=PROG) == 1
    assert "no installed plugin supplies the config file repo-settings.toml" in (
        capsys.readouterr().err
    )
    assert fake.calls == []


@pytest.mark.parametrize(
    "text",
    [
        *("nope", "example-org/.", "example-org/..", ".org/repo", ""),
        *("o/r?", "o/r#", "o/r%", "o/r r", "o/r\n"),
        *("o?/r", "o#/r", "o%/r", "o o/r", "o\n/r"),
    ],
)
def test_repo_name_refuses_what_is_not_org_slash_repo(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError) as caught:
        rb.repo_name(text)
    assert str(caught.value) == "must be ORG/REPO"


@pytest.mark.parametrize(
    "text", [REPO, "example-org/.github", "example-org/..x", "o/a.b"]
)
def test_repo_name_accepts_org_slash_repo_even_with_a_leading_dot(text: str) -> None:
    assert rb.repo_name(text) == text


def test_a_bad_repo_name_is_a_usage_error_that_says_what_it_wants(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        rb.main(["bootstrap", "nope"], prog=PROG)
    assert "argument ORG/REPO: must be ORG/REPO" in capsys.readouterr().err


def test_the_parser_names_its_command_and_arguments() -> None:
    parser = rb.build_parser(PROG)
    assert parser.format_help().startswith(f"usage: {PROG} [-h] {{bootstrap}} ...")
    assert "\nRepository tools.\n" in parser.format_help()
    assert " apply the standard repository settings\n" in parser.format_help()
    args = parser.parse_args(["bootstrap", REPO])
    assert args.verb == "bootstrap"


def test_the_bootstrap_help_shows_the_repo_argument(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as caught:
        rb.main(["bootstrap", "--help"], prog=PROG)
    assert caught.value.code == 0
    out = capsys.readouterr().out
    assert f"usage: {PROG} bootstrap [-h] [--dry-run] [--create]" in out
    assert "ORG/REPO" in out


@pytest.mark.usefixtures("plugin")
def test_two_keys_that_do_not_hold_are_both_named(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    gh_for(
        monkeypatch,
        repos={REPO: existing(has_wiki=True, has_projects=True)},
        ignored=("has_wiki", "has_projects"),
    )
    _, _, err = run(capsys, "bootstrap", REPO)
    assert (
        err
        == f"{PROG}: {REPO}: still differs after the update: has_wiki, has_projects\n"
    )


@pytest.mark.parametrize("subcommand", ["", "--dry-run"])
def test_a_repository_named_dot_github_is_bootstrapped(
    subcommand: str,
    installed: Installed,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = "example-org/.github"
    text = f'[defaults]\nhas_wiki = false\n[repos."{repo}"]\nhas_issues = false\n'
    installed.stub("example-plugin", files={rs.CONFIG_FILE: text})
    fake = gh_for(
        monkeypatch,
        repos={repo: {"has_wiki": True, "has_issues": True, "visibility": "public"}},
    )
    args = ["bootstrap", *([subcommand] if subcommand else []), repo]
    code, out, _ = run(capsys, *args)
    assert code == 0
    assert "has_issues: true -> false" in out
    assert fake.calls[0].path == "repos/example-org/.github"
    assert all(c.path == "repos/example-org/.github" for c in fake.calls)
    assert len(fake.of("PATCH")) == (0 if subcommand else 1)


# Each case: the config, what the repository has, and the whole PATCH body.
PAIRS = {
    "title only": (
        '[defaults]\nsquash_merge_commit_title = "PR_TITLE"\n',
        {
            "squash_merge_commit_title": "COMMIT_OR_PR_TITLE",
            "squash_merge_commit_message": "COMMIT_MESSAGES",
        },
        {
            "squash_merge_commit_title": "PR_TITLE",
            "squash_merge_commit_message": "COMMIT_MESSAGES",
        },
        ["squash_merge_commit_title"],
    ),
    "message only": (
        '[defaults]\nsquash_merge_commit_message = "BLANK"\n',
        {
            "squash_merge_commit_title": "COMMIT_OR_PR_TITLE",
            "squash_merge_commit_message": "COMMIT_MESSAGES",
        },
        {
            "squash_merge_commit_title": "COMMIT_OR_PR_TITLE",
            "squash_merge_commit_message": "BLANK",
        },
        ["squash_merge_commit_message"],
    ),
    "title only, with another key": (
        '[defaults]\nsquash_merge_commit_title = "PR_TITLE"\nhas_wiki = false\n',
        {
            "squash_merge_commit_title": "COMMIT_OR_PR_TITLE",
            "squash_merge_commit_message": "PR_BODY",
            "has_wiki": True,
            "has_issues": True,
        },
        {
            "squash_merge_commit_title": "PR_TITLE",
            "squash_merge_commit_message": "PR_BODY",
            "has_wiki": False,
        },
        ["squash_merge_commit_title", "has_wiki"],
    ),
}


@pytest.mark.parametrize("case", PAIRS)
def test_a_lone_squash_key_that_changes_is_sent_with_its_partners_current_value(
    case: str,
    installed: Installed,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config, have, body, changed = PAIRS[case]
    installed.stub("example-plugin", files={rs.CONFIG_FILE: config})
    fake = gh_for(monkeypatch, repos={REPO: existing(**have)})
    code, _, err = run(capsys, "bootstrap", REPO)
    assert (code, err) == (0, "")
    assert [json.loads(c.stdin) for c in fake.of("PATCH")] == [body]
    # Only the wanted key is logged and checked, not the partner sent with it.
    assert list(log_lines(home)[0]["changed"]) == changed  # type: ignore[call-overload]
    assert log_lines(home)[0]["verified"] is True


def test_a_lone_squash_key_that_already_matches_sends_no_patch(
    installed: Installed,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    installed.stub(
        "example-plugin",
        files={rs.CONFIG_FILE: '[defaults]\nsquash_merge_commit_title = "PR_TITLE"\n'},
    )
    fake = gh_for(
        monkeypatch,
        repos={
            REPO: existing(
                squash_merge_commit_title="PR_TITLE",
                squash_merge_commit_message="COMMIT_MESSAGES",
            )
        },
    )
    assert run(capsys, "bootstrap", REPO) == (0, f"{REPO}: up to date\n", "")
    assert fake.of("PATCH") == []
