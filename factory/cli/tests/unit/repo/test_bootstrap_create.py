# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for repository creation in tbhbdev repo bootstrap."""

import json
from typing import TYPE_CHECKING

import pytest
import unit.repo.test_bootstrap as support
from unit.repo.test_bootstrap import (
    GOOD,
    PROG,
    REPO,
    existing,
    gh_for,
    log_lines,
    run,
)

import tbhbdev.repo.bootstrap as rb
from tbhbdev.repo import settings as rs
from tbhbdev.repo import settings_plugin

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbdev.testing.fakes.plugins import Installed

home = support.home
plugin = support.plugin


@pytest.mark.usefixtures("plugin")
def test_a_missing_repo_without_create_exits_1_and_suggests_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = gh_for(monkeypatch)
    code, out, err = run(capsys, "bootstrap", REPO)
    assert (code, out) == (1, "")
    assert err == (
        f"{PROG}: {REPO} does not exist; to create it, add --create with "
        "--private or --public\n"
    )
    assert [c.method for c in fake.calls] == ["GET"]


@pytest.mark.usefixtures("plugin")
@pytest.mark.parametrize("flag", ["--private", "--public"])
def test_create_makes_the_repo_then_applies_the_settings(
    flag: str,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = gh_for(monkeypatch)
    code, out, err = run(capsys, "bootstrap", "--create", flag, REPO)
    assert (code, err) == (0, "")
    assert out.startswith(f"{REPO}: created\n")
    assert [(c.method, c.path) for c in fake.calls] == [
        ("GET", f"repos/{REPO}"),
        ("POST", "orgs/example-org/repos"),
        ("GET", f"repos/{REPO}"),
        ("PATCH", f"repos/{REPO}"),
        ("GET", f"repos/{REPO}"),
    ]
    visibility = flag.removeprefix("--")
    post = fake.of("POST")[0]
    assert json.loads(post.stdin) == {"name": "example-repo", "visibility": visibility}
    assert post.argv == [
        "gh",
        "api",
        "--method",
        "POST",
        "orgs/example-org/repos",
        "--input",
        "-",
    ]
    assert fake.repos[REPO]["visibility"] == visibility
    assert {k: fake.repos[REPO][k] for k in GOOD} == GOOD
    entry = log_lines(home)[0]
    assert entry["created"] is True
    assert entry["verified"] is True
    assert set(entry["changed"]) == {  # type: ignore[call-overload]
        "allow_merge_commit",
        "allow_rebase_merge",
        "squash_merge_commit_title",
        "squash_merge_commit_message",
        "delete_branch_on_merge",
        "has_wiki",
        "has_projects",
    }


@pytest.mark.usefixtures("plugin")
def test_create_dry_run_writes_nothing(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = gh_for(monkeypatch)
    code, out, err = run(
        capsys, "bootstrap", "--dry-run", "--create", "--private", REPO
    )
    assert (code, err) == (0, "")
    assert out == (
        f"would create {REPO} (private)\n"
        "settings it would get:\n"
        "allow_squash_merge: true\n"
        "allow_merge_commit: false\n"
        "allow_rebase_merge: false\n"
        'squash_merge_commit_title: "PR_TITLE"\n'
        'squash_merge_commit_message: "BLANK"\n'
        "delete_branch_on_merge: true\n"
        "has_issues: true\n"
        "has_wiki: false\n"
        "has_projects: false\n"
    )
    assert [c.method for c in fake.calls] == ["GET"]
    assert not (home / ".local").exists()


def test_bootstrap_dry_run_uses_supplied_settings(
    installed: Installed,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    installed.add("repo-settings", settings_plugin)
    fake = gh_for(monkeypatch)
    code, out, err = run(
        capsys, "bootstrap", "--dry-run", "--create", "--private", REPO
    )
    assert (code, err) == (0, "")
    assert out == (
        f"would create {REPO} (private)\n"
        "settings it would get:\n"
        "allow_squash_merge: false\n"
        "allow_merge_commit: true\n"
        "allow_rebase_merge: false\n"
        "delete_branch_on_merge: true\n"
        "has_wiki: false\n"
        "has_projects: false\n"
    )
    assert [c.method for c in fake.calls] == ["GET"]


@pytest.mark.usefixtures("plugin")
def test_an_existing_repo_with_another_visibility_exits_1_and_changes_nothing(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = gh_for(monkeypatch, repos={REPO: existing(has_wiki=True)})
    code, out, err = run(capsys, "bootstrap", "--create", "--public", REPO)
    assert (code, out) == (1, "")
    assert err == f"{PROG}: {REPO} exists and is private, not public; nothing changed\n"
    assert [c.method for c in fake.calls] == ["GET"]
    assert log_lines(home) == []


@pytest.mark.usefixtures("plugin")
def test_an_existing_repo_with_the_same_visibility_carries_on(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = gh_for(monkeypatch, repos={REPO: existing(has_wiki=True)})
    code, out, _ = run(capsys, "bootstrap", "--create", "--private", REPO)
    assert code == 0
    assert out.startswith(f"{REPO}: updated\n")
    assert fake.of("POST") == []
    assert len(fake.of("PATCH")) == 1
    assert log_lines(home)[0]["created"] is False


@pytest.mark.usefixtures("plugin")
def test_a_failed_create_exits_1_and_logs_nothing(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gh_for(
        monkeypatch,
        fail={("POST", "orgs/example-org/repos"): (1, "gh: Not Found (HTTP 404)\n")},
    )
    code, _, err = run(capsys, "bootstrap", "--create", "--private", REPO)
    assert code == 1
    assert err == (
        f"{PROG}: gh api POST orgs/example-org/repos failed (exit 1): "
        "gh: Not Found (HTTP 404)\n"
    )
    assert log_lines(home) == []


@pytest.mark.usefixtures("plugin")
def test_a_created_repo_is_logged_even_when_the_update_fails(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gh_for(
        monkeypatch,
        fail={("PATCH", f"repos/{REPO}"): (1, "gh: Forbidden (HTTP 403)\n")},
    )
    code, _, err = run(capsys, "bootstrap", "--create", "--private", REPO)
    assert code == 1
    assert "HTTP 403" in err
    entry = log_lines(home)[0]
    assert entry["repo"] == REPO
    assert entry["created"] is True
    assert entry["verified"] is False
    assert entry["changed"] != {}


# What a new repository's settings change to under CONFIG, as the log shows them.
FRESH_CHANGED: dict[str, list[object]] = {
    "allow_merge_commit": [True, False],
    "allow_rebase_merge": [True, False],
    "squash_merge_commit_title": ["COMMIT_OR_PR_TITLE", "PR_TITLE"],
    "squash_merge_commit_message": ["COMMIT_MESSAGES", "BLANK"],
    "delete_branch_on_merge": [False, True],
    "has_wiki": [True, False],
    "has_projects": [True, False],
}
BAD_GATEWAY = "gh: Bad Gateway (HTTP 502)\n"
FORBIDDEN = "gh: Forbidden (HTTP 403)\n"
GET_502 = f"gh api GET repos/{REPO} failed (exit 1): gh: Bad Gateway (HTTP 502)"
PATCH_403 = f"gh api PATCH repos/{REPO} failed (exit 1): gh: Forbidden (HTTP 403)"
# Each failure after a create: what fails, the calls made, and the log's changes.
AFTER_CREATE: dict[str, tuple[dict[str, object], int, dict[str, list[object]], str]] = {
    # The read right after the create: the changes aren't known yet.
    "read after create": ({"fail_get": {2: (1, BAD_GATEWAY)}}, 3, {}, GET_502),
    "update": (
        {"fail": {("PATCH", f"repos/{REPO}"): (1, FORBIDDEN)}},
        4,
        FRESH_CHANGED,
        PATCH_403,
    ),
    "read after update": (
        {"fail_get": {3: (1, BAD_GATEWAY)}},
        5,
        FRESH_CHANGED,
        GET_502,
    ),
}


@pytest.mark.usefixtures("plugin")
@pytest.mark.parametrize("log_works", [True, False])
@pytest.mark.parametrize("kind", AFTER_CREATE)
def test_every_failure_after_a_create_is_logged_and_reports_the_gh_error(
    kind: str,
    log_works: bool,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fails, count, changed, message = AFTER_CREATE[kind]
    fake = gh_for(monkeypatch, **fails)
    if not log_works:
        state = home / "example-state"
        state.write_text("not a directory")
        monkeypatch.setenv("XDG_STATE_HOME", str(state))
    code, out, err = run(capsys, "bootstrap", "--create", "--private", REPO)
    assert (code, out) == (1, "")
    # The gh failure is the one reported, even when the log can't be written.
    assert err == f"{PROG}: {message}\n"
    assert [c.method for c in fake.calls] == ["GET", "POST", "GET", "PATCH", "GET"][
        :count
    ]
    if log_works:
        assert log_lines(home) == [
            {
                "v": 1,
                "ts": "2026-11-09T13:30:05Z",
                "repo": REPO,
                "created": True,
                "changed": changed,
                "verified": False,
            }
        ]


@pytest.mark.usefixtures("plugin")
def test_a_failed_read_of_an_existing_repo_after_its_update_logs_nothing(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gh_for(
        monkeypatch,
        repos={REPO: existing(has_wiki=True)},
        fail_get={2: (1, BAD_GATEWAY)},
    )
    code, _, err = run(capsys, "bootstrap", REPO)
    assert code == 1
    assert err == f"{PROG}: {GET_502}\n"
    assert log_lines(home) == []


def test_a_created_repo_with_nothing_to_change_is_logged_without_a_patch(
    installed: Installed,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    installed.stub("example-plugin", files={rs.CONFIG_FILE: "[defaults]\n"})
    fake = gh_for(monkeypatch)
    code, out, _ = run(capsys, "bootstrap", "--create", "--public", REPO)
    assert (code, out) == (0, f"{REPO}: created\n0 changes\n")
    assert fake.of("PATCH") == []
    assert log_lines(home) == [
        {
            "v": 1,
            "ts": "2026-11-09T13:30:05Z",
            "repo": REPO,
            "created": True,
            "changed": {},
            "verified": True,
        }
    ]


def test_create_repo_splits_at_the_first_slash(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = gh_for(monkeypatch)
    rb.create_repo("example-org/example-repo", "public")
    assert fake.calls[0].path == "orgs/example-org/repos"
    assert json.loads(fake.calls[0].stdin) == {
        "name": "example-repo",
        "visibility": "public",
    }
    rb.create_repo("a/b/c", "public")
    assert fake.calls[1].path == "orgs/a/repos"
    assert json.loads(fake.calls[1].stdin)["name"] == "b/c"
