# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for gh invocation, environment, and failures in repo bootstrap."""

import re
import subprocess
from pathlib import Path

import pytest
import test_alpha_repo_bootstrap as support
from test_alpha_repo_bootstrap import NOT_FOUND, PROG, REPO, existing, gh_for, run

import tbhbdev.alpha.repo_bootstrap as rb

home = support.home
plugin = support.plugin

# GitHub's owner rule, and the repository-name rule: the same characters, a
# leading dot allowed, but never "." or "..".
OWNER = r"[A-Za-z0-9_-][A-Za-z0-9_.-]*"
NAME = r"(?!\.{1,2}\Z)[A-Za-z0-9_.-]+"
ALLOWED_CALLS = (
    ("GET", re.compile(rf"repos/{OWNER}/{NAME}\Z")),
    ("PATCH", re.compile(rf"repos/{OWNER}/{NAME}\Z")),
    ("POST", re.compile(rf"orgs/{OWNER}/repos\Z")),
)
# Every variable that would make gh use some credential but the agent's config.
DROPPED = (
    "GH_TOKEN",
    "GH_HOST",
    "GITHUB_TOKEN",
    "GITHUB_ENTERPRISE_TOKEN",
    "GH_ENTERPRISE_TOKEN",
)


# ------------------------------------------------------------ gh failures


@pytest.mark.usefixtures("plugin")
@pytest.mark.parametrize(
    ("code", "stderr", "suggests_create"),
    [
        (1, NOT_FOUND, True),
        (1, "gh: Not Found (HTTP 404)\nextra line\n", True),
        (1, "gh: Forbidden (HTTP 403)\n", False),
        (1, "gh: Internal Server Error (HTTP 500)\n", False),
        (4, NOT_FOUND, False),
        (2, "", False),
        (1, "gh: Not Found (HTTP 405)\n", False),
    ],
)
def test_a_404_is_told_from_other_gh_failures_by_exit_code_and_stderr(
    code: int,
    stderr: str,
    suggests_create: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    gh_for(monkeypatch, fail={("GET", f"repos/{REPO}"): (code, stderr)})
    status, out, err = run(capsys, "bootstrap", REPO)
    assert (status, out) == (1, "")
    assert ("--create" in err) is suggests_create
    assert err.count("\n") == 1
    if not suggests_create:
        why = " ".join(stderr.split())
        tail = f" {why}" if why else ""
        assert err == f"{PROG}: gh api GET repos/{REPO} failed (exit {code}):{tail}\n"


@pytest.mark.usefixtures("plugin")
def test_a_404_on_create_is_not_the_missing_repo_case(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = gh_for(
        monkeypatch,
        fail={("POST", "orgs/example-org/repos"): (1, NOT_FOUND)},
    )
    code, _, err = run(capsys, "bootstrap", "--create", "--private", REPO)
    assert code == 1
    assert "failed (exit 1)" in err
    assert [c.method for c in fake.calls] == ["GET", "POST"]


@pytest.mark.usefixtures("plugin")
def test_gh_missing_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def missing(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError(2, "No such file or directory", "gh")

    monkeypatch.setattr(subprocess, "run", missing)
    code, out, err = run(capsys, "bootstrap", REPO)
    assert (code, out) == (1, "")
    assert err == f"{PROG}: cannot run gh: [Errno 2] No such file or directory: 'gh'\n"


@pytest.mark.usefixtures("plugin")
@pytest.mark.parametrize(
    ("stdout", "why"),
    [
        ("not json", "replied with something that isn't JSON"),
        ("[]", "replied with something that isn't an object"),
        ('"x"', "replied with something that isn't an object"),
    ],
)
def test_an_unusable_reply_exits_1(
    stdout: str,
    why: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    gh_for(monkeypatch, stdout={("GET", f"repos/{REPO}"): stdout})
    code, _, err = run(capsys, "bootstrap", REPO)
    assert code == 1
    assert err == f"{PROG}: gh api GET repos/{REPO} {why}\n"


# --------------------------------------------------------------- the calls


@pytest.mark.usefixtures("plugin")
@pytest.mark.parametrize(
    "args",
    [
        ["bootstrap", REPO],
        ["bootstrap", "--dry-run", REPO],
        ["bootstrap", "--create", "--private", REPO],
        ["bootstrap", "--create", "--public", "--dry-run", REPO],
    ],
)
@pytest.mark.parametrize("state", ["missing", "drifted", "good"])
def test_only_get_and_patch_on_the_repo_and_post_on_the_org_are_ever_called(
    args: list[str],
    state: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repos = {
        "missing": dict[str, dict[str, object]](),
        "drifted": {REPO: existing(has_wiki=True)},
        "good": {REPO: existing()},
    }[state]
    fake = gh_for(monkeypatch, repos=repos)
    rb.main(args, prog=PROG)
    capsys.readouterr()
    assert fake.calls
    for call in fake.calls:
        assert call.argv[:3] == ["gh", "api", "--method"]
        assert any(
            call.method == method and pattern.fullmatch(call.path)
            for method, pattern in ALLOWED_CALLS
        ), (call.method, call.path)
        assert (
            re.search(r"ruleset|protection|collaborator|team|hook|branches", call.path)
            is None
        )
    if "--dry-run" in args:
        assert {c.method for c in fake.calls} == {"GET"}


@pytest.mark.usefixtures("plugin")
def test_gh_runs_with_the_gh_agent_dir_and_no_token_or_host_variable(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GH_CONFIG_DIR", "/example/other-config")
    monkeypatch.setenv("EXAMPLE_VAR", "example-value")
    for name in DROPPED:
        monkeypatch.setenv(name, "example-value")
    fake = gh_for(monkeypatch, repos={REPO: existing(has_wiki=True)})
    assert run(capsys, "bootstrap", REPO)[0] == 0
    assert len(fake.calls) == 3
    for call in fake.calls:
        assert not set(DROPPED) & set(call.env)
        assert call.env["GH_CONFIG_DIR"] == str(home / ".config" / "gh-agent")
        assert call.env["EXAMPLE_VAR"] == "example-value"
        assert call.env["HOME"] == str(home)
        assert call.kwargs["capture_output"] is True
        assert call.kwargs["text"] is True
        assert call.kwargs["check"] is False
        # Nothing secret or environmental is on argv.
        assert call.argv[:3] == ["gh", "api", "--method"]
        assert len(call.argv) <= 7
        assert "example-value" not in " ".join(call.argv)
    assert [c.stdin for c in fake.of("GET")] == ["", ""]


@pytest.mark.parametrize("name", DROPPED)
def test_gh_env_drops_each_token_and_host_variable(name: str) -> None:
    env = {"A": "1", name: "example-value"}
    assert rb.gh_env(env, Path("/example/home")) == {
        "A": "1",
        "GH_CONFIG_DIR": "/example/home/.config/gh-agent",  # gitleaks:allow
    }
    assert name in env


def test_gh_env_drops_all_five_and_sets_the_config_dir() -> None:
    env = dict.fromkeys(DROPPED, "example-value")
    env |= {"A": "1", "GH_CONFIG_DIR": "/example/x", "GH_PAGER": "cat"}
    assert rb.gh_env(env, Path("/example/home")) == {
        "A": "1",
        "GH_PAGER": "cat",
        "GH_CONFIG_DIR": "/example/home/.config/gh-agent",  # gitleaks:allow
    }
    assert set(DROPPED) <= set(env)
    assert env["GH_CONFIG_DIR"] == "/example/x"


def test_the_dropped_variables_are_exactly_these_five() -> None:
    assert set(DROPPED) == set(rb.DROPPED_ENV)


def test_gh_env_overrides_only_the_config_dir_otherwise() -> None:
    env = {"A": "1", "GH_CONFIG_DIR": "/example/x"}
    assert rb.gh_env(env, Path("/example/home")) == {
        "A": "1",
        "GH_CONFIG_DIR": "/example/home/.config/gh-agent",  # gitleaks:allow
    }
    assert env["GH_CONFIG_DIR"] == "/example/x"
