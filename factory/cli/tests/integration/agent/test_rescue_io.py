"""Exercise fault publication with real Git and Gitleaks."""

import json
import os
import signal
import subprocess
import threading
import time
from contextlib import ExitStack
from dataclasses import replace
from functools import partial
from unittest.mock import Mock
lazy from pathlib import Path

import httpx2
import pytest
from fake_tool import PRIVATE_CONFIG, RULES_BEYOND_ONE
from run_host_fixtures import preparation

from tbhbdev.agent import process_group, push, rescue, runfiles
from tbhbdev.agent.model import Profile
from tbhbdev.agent.run_host import completion, draft_pr, harness, state
from tbhbdev.guard import pre_push_guard
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import (
    commit,
    constant,
    git,
    host_settings,
    make_run,
    repository,
    run_request,
)

BRANCH = "agent/example"
REF = f"refs/heads/{BRANCH}"
START_REF = "refs/heads/topic"
STACK_REF = "refs/pull/12/head"
OWN_SUBJECT = "fix: finish build work"
REPO = "tbhb-dev/example-repo"
FOUND = "kept local: secret scan found a secret"
UNAVAILABLE = "kept local: secret scan unavailable"
PULLS = f"https://api.github.com/repos/{REPO}/pulls"
SAVE_FAILURE = "kept local: could not save the run checkout"
PUBLISH_FAILURE = "kept local: could not publish the run branch"
STOP_WAIT = 30.0


@pytest.fixture(autouse=True)
def pulls(monkeypatch: pytest.MonkeyPatch) -> Mock:
    send = Mock(
        return_value=httpx2.Response(200, json=[{"number": 7, "state": "closed"}])
    )
    client = partial(httpx2.Client, transport=httpx2.MockTransport(send))
    monkeypatch.setattr(httpx2, "Client", client)
    return send


@pytest.fixture
def checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> tuple[Path, str, Mock]:
    private = tmp_path / "private.toml"
    monkeypatch.setattr(draft_pr.attribution, "opened_by", constant((None, None)))
    monkeypatch.setattr(rescue.secret_scan, "private_config", lambda: private)
    policy = PRIVATE_CONFIG + RULES_BEYOND_ONE
    if change != "missing private config":
        canary = "test-rule" if change == "no private canary" else "tbhb-private-canary"
        private.write_text(policy.replace("tbhb-private-canary", canary))
    workspace, _ = repository(tmp_path)
    origin = tmp_path / "origin"
    (workspace / ".gitleaks.toml").touch()
    if change == "vendored secret":
        rules = workspace / rescue.VENDORED_RULES
        rules.parent.mkdir(parents=True)
        rules.write_text('[[rules]]\nid = "example-rule"\nregex = "test-value"\n')
    base = commit(workspace, "configure scan")
    start_tip = "main^" if change == "start ref moved" else "main"
    git(workspace, "push", "origin", "main", f"{start_tip}:{START_REF}")
    git(workspace, "switch", "-c", BRANCH)
    original = rescue.push.remote_git

    def local(path: Path, *args: str, token: str | None = None) -> str:
        assert path != workspace
        args = tuple(str(origin) if arg.startswith("https://") else arg for arg in args)
        if change == "missing base" and "--symref" in args:
            return ""
        return original(path, *args, token=token)

    remote = Mock(wraps=local)
    monkeypatch.setattr(rescue.push, "remote_git", remote)
    tok = (
        Mock(side_effect=rescue.credentials.Invalid(rescue.credentials.FRESH_REFUSAL))
        if change == "credential refused"
        else Mock(return_value="fresh-token")
    )
    monkeypatch.setattr(rescue.credentials, "github_token", tok)
    monkeypatch.setattr(host_tools, "search", lambda: os.environ["PATH"])
    monkeypatch.setattr(pre_push_guard, "agent_fingerprint", Mock(return_value=""))
    monkeypatch.setattr(pre_push_guard, "public_keys", Mock(side_effect=OSError))
    mock_scan_failure(monkeypatch, change)
    return workspace, base, remote


def mock_scan_failure(monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    errors = {"silent error": "0 commits scanned", "scan error": "ERR scan failed"}
    if change in (*errors, "finding without commit", "scan timeout", "scan missing"):
        real_run = subprocess.run

        def run(
            argv: list[str], **kwargs: object
        ) -> subprocess.CompletedProcess[bytes]:
            if Path(argv[0]).name != "gitleaks":
                return real_run(argv, **kwargs)  # type: ignore[call-overload]
            if change == "scan timeout":
                raise subprocess.TimeoutExpired(argv, 60)
            if change == "scan missing":
                raise FileNotFoundError(argv[0])
            code = rescue.FINDING if change == "finding without commit" else 0
            return subprocess.CompletedProcess(
                argv, code, b"", errors.get(change, "").encode()
            )

        monkeypatch.setattr("tbhbdev.support.process.subprocess.run", run)


@pytest.mark.parametrize(
    ("change", "result"),
    [
        ("dirty", "published"),
        ("other domain", "published"),
        ("credential refused", f"kept local: {rescue.credentials.FRESH_REFUSAL}"),
        (
            "unsigned",
            f"kept local: {REF}: agent commit {{sha}} lacks a valid agent signature",
        ),
        ("start ref", "published"),
        ("start ref moved", "kept local: start ref moved"),
        ("protected", "kept local: refs/heads/main: push to a protected branch"),
        ("vendored secret", FOUND),
        ("earlier private secret", FOUND),
        ("finding without commit", FOUND),
        ("missing private config", UNAVAILABLE),
        ("no private canary", UNAVAILABLE),
        ("silent error", UNAVAILABLE),
        ("scan error", UNAVAILABLE),
        ("scan timeout", UNAVAILABLE),
        ("scan missing", UNAVAILABLE),
        (
            "checkout error",
            f"{SAVE_FAILURE}: CalledProcessError: exit status 128",
        ),
        (
            "symlink index",
            f"{SAVE_FAILURE}: OSError: unexpected symlink in run Git metadata",
        ),
        (
            "invalid merge head",
            f"{SAVE_FAILURE}: ValueError: invalid run MERGE_HEAD",
        ),
        (
            "start ref rewrite",
            f"{PUBLISH_FAILURE}: CalledProcessError: exit status 1",
        ),
        ("switched", "kept local: checkout left the run branch"),
        ("uncertain", "kept local: harness shutdown unconfirmed"),
        ("already pushed", "nothing to publish"),
        ("empty commit", "no work to rescue"),
        ("reverted after push", "published"),
        ("start ref empty commit", "no work to rescue"),
        ("start ref reverted after push", "published"),
        ("nothing", "nothing to publish"),
        ("base only", "nothing to publish"),
        ("clean exit", ""),
        ("review", ""),
        ("fix", ""),
    ],
)
def test_fault_publication(
    checkout: tuple[Path, str, Mock], change: str, result: str, pulls: Mock
) -> None:
    workspace, base, remote = checkout
    start_ref = {"protected": "refs/heads/main"}.get(change)
    start_ref = START_REF if change.startswith("start ref") else start_ref
    target = f"example.invalid/{REPO}" if change == "other domain" else REPO
    request = run_request(
        repo=target, start_ref=start_ref, fetch_refs=[start_ref or START_REF]
    )
    profile = {"review": Profile.REVIEW, "fix": "fix"}.get(change)
    if profile is not None:
        request = Mock(wraps=request, profile=profile)
    files = runfiles.RunFiles(workspace.parent / "runs", "example")
    files.write("launched", "\n")
    files.write("base", base)
    if change == "base only":
        files.write("head", base)
    if change == "start ref reverted after push":
        files.write("branch", "topic")
    files.uncertain = change == "uncertain"
    run = Mock(state.Run, files=files, request=request, settings=host_settings())
    change_checkout(workspace, change)
    if change == "unsigned":
        result = result.format(sha=git(workspace, "rev-parse", REF)[:7])
    drafted = rescue.on_fault(run, workspace, 0 if change == "clean exit" else 7)
    assert (drafted is None) == (change in ("review", "fix"))
    log = files.path("log")
    assert log.exists() == bool(result)
    if result:
        assert log.read_text().startswith(f"fault publication: {result}")
    calls = [call.args[1] for call in remote.call_args_list]
    assert ("push" in calls) == (result == "published" or change == "start ref rewrite")
    if result == "published":
        destination = start_ref or REF
        tip = git(workspace, "rev-parse", REF)
        assert remote.call_args.args[-1] == f"{tip}:{destination}"
        assert remote.call_args.kwargs == {"token": "fresh-token"}
        assert files.path("branch").read_text() == destination.split("/", 2)[-1]
    if change in ("unsigned", "start ref moved"):
        assert files.path("head").read_text() == git(workspace, "rev-parse", REF)
    assert pulls.call_args_list == []
    if change in ("dirty", "switched"):
        assert git(workspace, "log", "-1", "--format=%ae") == "run-launcher"


@pytest.mark.parametrize(
    ("error", "cause"),
    [
        (
            rescue.GitHubAppError("installation unavailable"),
            "GitHubAppError: installation unavailable",
        ),
        (ValueError("x" * 400), "ValueError: " + "x" * 400),
        (
            subprocess.TimeoutExpired(["git", "push", "private argument"], 30),
            "TimeoutExpired: timed out after 30 seconds",
        ),
    ],
)
def test_publish_reports_failure_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception, cause: str
) -> None:
    workspace, _ = repository(tmp_path)
    base = git(workspace, "rev-parse", "HEAD")
    git(workspace, "switch", "-c", BRANCH)
    (workspace / "work.txt").write_text("work\n")
    commit(workspace, "build work")
    run, _ = launched_run(workspace, base)
    monkeypatch.setattr(rescue, "publish_commit", Mock(side_effect=error))

    assert rescue.publish(run, workspace) == f"{PUBLISH_FAILURE}: {cause}"[:300]


@pytest.mark.parametrize("change", ["pending merge"])
def test_pending_merge_excludes_main_history(checkout: tuple[Path, str, Mock]) -> None:
    workspace, base, _ = checkout
    upstream = workspace.parent / "clone"
    git(upstream, "pull", "--ff-only")
    (upstream / "upstream").write_text("host-x")
    main = commit(upstream, "advance main")
    git(upstream, "push", "origin", "main")
    (workspace / "work").write_text("build work")
    before = commit(workspace, "build work")
    git(workspace, "fetch", "origin", "main")
    git(
        workspace,
        "-c",
        "user.name=Example",
        "-c",
        "user.email=example@example.com",
        "merge",
        "--no-commit",
        main,
    )
    run, _ = launched_run(workspace, base)

    assert rescue.publish(run, workspace) == "published"

    tip = git(workspace, "rev-parse", "HEAD")
    assert git(workspace, "show", "-s", "--format=%P", tip) == f"{before} {main}"
    assert git(workspace, "show", "-s", "--format=%s", tip) == rescue.SAVE
    assert git(workspace.parent / "origin", "rev-parse", REF) == tip


@pytest.fixture
def agent_key(tmp_path: Path) -> Path:
    key = tmp_path / "agent-key"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
        check=True,
        capture_output=True,
    )
    return key


@pytest.mark.parametrize(
    "change",
    [
        "signed",
        "unsigned after rebase",
        "run secret",
        "main secret",
        "topic",
        "merged main secret",
        "merge resolution secret",
    ],
)
def test_publication_after_main_advances(
    checkout: tuple[Path, str, Mock],
    agent_key: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    workspace, base, remote = checkout
    fingerprint = pre_push_guard.key_fingerprint(str(agent_key.with_suffix(".pub")))
    assert fingerprint
    monkeypatch.setattr(pre_push_guard, "agent_fingerprint", lambda: fingerprint)
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="Example",
        GIT_AUTHOR_EMAIL=pre_push_guard.AGENT_EMAIL,
        GIT_COMMITTER_NAME="Example",
        GIT_COMMITTER_EMAIL="example@example.com",
    )
    start_ref = START_REF if change == "topic" or change.startswith("merge") else None
    if start_ref:
        (workspace / "topic").write_text("topic work")
        base = commit(workspace, "existing topic work", env=env)
        git(workspace, "push", "origin", f"HEAD:{start_ref}")

    upstream = workspace.parent / "clone"
    git(upstream, "pull", "--ff-only")
    (upstream / "upstream").write_text("host-x" if "main secret" in change else "main")
    if change == "run secret":
        (upstream / ".gitleaks.toml").unlink()
    main = commit(upstream, "advance main", env=env)
    git(upstream, "push", "origin", "main")

    conflict = "upstream" if change == "merge resolution secret" else "work"
    work = workspace / conflict
    work.write_text("host-x" if change == "run secret" else "build work")
    commit(workspace, "build work", env=env)
    if change == "run secret":
        work.unlink()
        commit(workspace, "remove test value", env=env)
    origin = workspace.parent / "origin"
    git(workspace, "fetch", str(origin), "HEAD")
    assert git(workspace, "rev-parse", "FETCH_HEAD") == main
    assert git(workspace, "rev-parse", "refs/remotes/origin/main") != main
    signing = ("-c", "gpg.format=ssh", "-c", f"user.signingkey={agent_key}")
    sign = "--no-gpg-sign" if change == "unsigned after rebase" else "-S"
    if start_ref:
        git(workspace, *signing, "commit", "--amend", "--no-edit", sign, env=env)
    integrate(workspace, change, (*signing, sign), main, env)
    tip = git(workspace, "rev-parse", "HEAD")
    files = runfiles.RunFiles(workspace.parent / "runs", "example")
    files.write("base", base)
    request = run_request(start_ref=start_ref, fetch_refs=[START_REF])
    run = Mock(state.Run, files=files, request=request, settings=host_settings())

    result = rescue.publish(run, workspace)

    found = f"{FOUND} in commit "
    rule = " (rule tailnet-host-1)"
    earlier = git(workspace, "rev-parse", "HEAD^")[:7]
    refusals = {
        "unsigned after rebase": f"agent commit {tip[:7]} lacks a valid agent sig",
        "run secret": f"{found}{earlier}{rule}",
        "merge resolution secret": f"{found}{tip[:7]}{rule}",
    }
    if change in refusals:
        assert refusals[change] in result
        assert "host-x" not in result
    else:
        assert result == "published"
        assert git(origin, "rev-parse", start_ref or REF) == tip
    assert any(call.args[1] == "push" for call in remote.call_args_list) == (
        result == "published"
    )


def integrate(
    workspace: Path,
    change: str,
    signing: tuple[str, ...],
    main: str,
    env: dict[str, str],
) -> None:
    """Rebase onto main, or merge it, resolving a conflict with a secret."""
    *config, sign = signing
    if change == "merge resolution secret":
        with pytest.raises(subprocess.CalledProcessError):
            git(workspace, *config, "merge", "--no-edit", sign, main, env=env)
        (workspace / "upstream").write_text("host-x")
        git(workspace, "add", ".", env=env)
        git(workspace, *config, "commit", "--no-edit", sign, env=env)
        return
    merging = change == "topic" or change.startswith("merged")
    operation = ("merge", "--no-edit") if merging else ("rebase",)
    git(workspace, *config, *operation, sign, main, env=env)


def change_checkout(workspace: Path, change: str) -> None:
    if change in ("nothing", "base only"):
        return
    if change == "switched":
        git(workspace, "switch", "-c", "other")
    if change == "start ref rewrite":
        git(workspace, "reset", "--hard", "HEAD^")
        (workspace / ".gitleaks.toml").touch()
    notes = workspace / "notes"
    secrets = {"vendored secret": "test-value", "earlier private secret": "host-x"}
    if change not in ("empty commit", "start ref empty commit"):
        notes.write_text(secrets.get(change, "repo-x"))
    if change == "unsigned":
        env = dict(os.environ, GIT_AUTHOR_EMAIL=pre_push_guard.AGENT_EMAIL)
        commit(workspace, "unsigned work", env=env)
    commits = (
        "already pushed",
        "earlier private secret",
        "empty commit",
        "reverted after push",
    )
    if change.startswith("start ref") or change in commits:
        commit(workspace, "build work")
    if change == "earlier private secret":
        notes.write_text("clean")
        commit(workspace, "remove test value")
    if change == "already pushed":
        git(workspace, "push", "origin", REF)
    if change in ("reverted after push", "start ref reverted after push"):
        dest = START_REF if change.startswith("start ref") else REF
        git(workspace, "push", "origin", f"HEAD:{dest}")
        notes.unlink()
        commit(workspace, "revert build work")
    if change == "checkout error":
        (workspace / ".git/index.lock").touch()
    if change == "symlink index":
        index = workspace / ".git/index"
        index.symlink_to(index.rename(index.with_name("original-index")))
    if change == "invalid merge head":
        (workspace / ".git/MERGE_HEAD").write_text("invalid\n")


@pytest.mark.parametrize(
    ("change", "refusal"),
    [
        ("dirty with commit", ""),
        ("already pushed", ""),
        ("without opener", ""),
        ("without token", f"cannot check {BRANCH}"),
        ("get denied", f"cannot check {BRANCH}"),
        ("get offline", f"cannot check {BRANCH}"),
        ("large", "401 lines, limit 400"),
        ("missing base", "cannot verify the published tip and base branch"),
        ("post denied", "draft attempt failed"),
        ("invalid number", "PR creation returned no number"),
        ("title finding", "gitleaks finds a secret"),
        ("stacked", ""),
        ("stacked base only", "no run commit has a valid pull request title"),
        ("stacked invalid title", "no run commit has a valid pull request title"),
        ("stacked missing base", "cannot verify the fetched base commits"),
    ],
)
def test_fault_draft(
    checkout: tuple[Path, str, Mock],
    change: str,
    refusal: str,
    pulls: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace, base, remote = checkout
    rc = 11 if change == "already pushed" else 124
    run, ready = launched_run(workspace, base)
    if change.startswith("stacked"):
        (workspace / "stack.txt").write_text("base work\n")
        stacked_base = commit(workspace, "chore: prepare the stack base")
        run.request = replace(run.request, fetch_refs=(STACK_REF,))
        if change != "stacked missing base":
            run.files.write("fetched_bases", stacked_base)
    tip, subject = prepare_fault_draft_checkout(workspace, change, monkeypatch)
    pulls.configure_mock(side_effect=replies(change))
    # The last token is for the end record's own PR lookup, which gets none here.
    tokens, header = {"without token": ([None, None, None], None)}.get(
        change, (["rescue", "fresh", None], "Bearer fresh")
    )
    monkeypatch.setattr(rescue.credentials, "github_token", Mock(side_effect=tokens))
    assert completion.finish(run, ready, None, rc) == rc
    assert run.files.path("exit_code").read_text() == f"{rc}\n"
    assert remote.call_args_list[0].kwargs["token"] == tokens[0]
    requests = [call.args[0] for call in pulls.call_args_list]
    posted = not refusal or change in ("post denied", "invalid number")
    assert [request.method for request in requests] == ["GET"] + ["POST"] * posted
    assert {request.headers.get("Authorization") for request in requests} == {header}
    assert requests[0].url.params["state"] == "all"
    log = run.files.path("log").read_text()
    if refusal:
        assert_refused_pr(run, change)
        assert f"draft pull request: not opened: {refusal}" in log
        if change == "large":
            assert git(workspace.parent / "origin", "rev-parse", REF) == tip
            assert run.files.path("branch").read_text() == BRANCH
    else:
        assert str(requests[1].url) == PULLS
        payload = json.loads(requests[1].content)
        assert (payload["title"], payload["head"]) == (subject, BRANCH)
        assert payload["draft"] is True
        assert run.files.path("pr").read_text().strip() == "31"
        assert "draft pull request: opened 31" in log
        if change == "dirty with commit":
            assert "gazelle" in payload["body"]


def assert_refused_pr(run: state.Run, change: str) -> None:
    """A refused draft leaves no PR number.

    Without a token nothing is published and no branch is recorded; otherwise the
    end record's own lookup finds no token.
    """
    pr = run.files.path("pr")
    expected = None if change == "without token" else "unknown"
    assert (pr.read_text() if pr.exists() else None) == expected


def prepare_fault_draft_checkout(
    workspace: Path, change: str, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, str]:
    if change == "stacked base only":
        return git(workspace, "rev-parse", "HEAD"), ""
    subject = {
        "title finding": "fix: host-x",
        "stacked invalid title": "build work",
    }.get(change, OWN_SUBJECT)
    if change == "large":
        (workspace / "large.py").write_text("n = 1\n" * 401)
    (workspace / "work.txt").write_text("work\n")
    tip = commit(workspace, subject)
    if change in ("already pushed", "without token"):
        git(workspace, "push", "origin", REF)
    error = OSError if change == "already pushed" else None
    if change in ("already pushed", "dirty with commit"):
        monkeypatch.setattr(draft_pr.attribution, "opened_by", constant(("root", None)))
        monkeypatch.setattr(draft_pr.opened, "record_opened", Mock(side_effect=error))
    if change == "dirty with commit":
        staged = workspace / ".git/tbhbdev-preflight" / f"{tip}.stages"
        staged.parent.mkdir()
        tree = git(workspace, "rev-parse", "HEAD^{tree}")
        staged.write_text(f"tree {tree}\ngazelle PASS\n")
        second = commit(workspace, "next change")
        (staged.parent / f"{second}.stages").touch()
        (workspace / "tracked").write_text("unfinished\n")
    return tip, subject


def replies(change: str) -> list[httpx2.Response | Exception]:
    lookup = httpx2.Response(403 if change == "get denied" else 200, json=[])
    first = httpx2.ConnectError("offline") if change == "get offline" else lookup
    number = 0 if change == "invalid number" else 31
    status = 403 if change == "post denied" else 201
    return [first, httpx2.Response(status, json={"number": number})]


def launched_run(
    workspace: Path, base: str, *, start_ref: str | None = None
) -> tuple[state.Run, state.Prepared]:
    run = make_run(
        workspace.parent,
        start_ref=start_ref,
        fetch_refs=[start_ref] if start_ref else [],
    )
    run.bazel_shutdown = {}
    ready = preparation(run)
    ready = replace(ready, paths=replace(ready.paths, worktree=str(workspace)))
    run.files.write("launched", "\n")
    run.files.write("base", base)
    return run, ready


@pytest.mark.parametrize(
    ("change", "rc", "earlier_publish", "dirty"),
    [
        ("secret scan refusal rc 3", 3, False, False),
        ("refused gate rc 9", 9, False, False),
        ("interrupted rc 143", 143, False, False),
        ("hook left no new tip rc 0", 0, False, True),
        ("later commit after earlier publish rc 9", 9, True, False),
        ("later commit after earlier publish rc 0", 0, True, False),
        ("later commit after earlier publish rc 143", 143, True, False),
    ],
)
def test_run_end_publishes_unpublished_head(
    checkout: tuple[Path, str, Mock],
    rc: int,
    *,
    earlier_publish: bool,
    dirty: bool,
    pulls: Mock,
) -> None:
    workspace, base, remote = checkout
    origin = workspace.parent / "origin"
    run, ready = launched_run(workspace, base)
    if earlier_publish:
        (workspace / "first.txt").write_text("first\n")
        commit(workspace, "earlier commit")
        git(workspace, "push", "origin", REF)
        run.files.write("branch", BRANCH)
    (workspace / "work.txt").write_text("work\n")
    tip = commit(workspace, OWN_SUBJECT)
    if rc == 9:
        run.files.write("head", tip)
    if dirty:
        (workspace / "untracked.txt").write_text("untracked\n")
    pulls.configure_mock(side_effect=replies(""))

    assert completion.finish(run, ready, None, rc) == rc

    assert git(origin, "rev-parse", REF) == tip
    assert run.files.path("head").read_text() == tip
    assert run.files.path("branch").read_text() == BRANCH
    assert run.files.path("pr").read_text().strip() == "31"
    log = run.files.path("log").read_text()
    exit_note = f" (exit_code={rc})" if rc else ""
    assert f"fault publication: published{exit_note}\n" in log
    assert "draft pull request: opened 31\n" in log
    assert any(call.args[1] == "push" for call in remote.call_args_list)
    requests = [call.args[0] for call in pulls.call_args_list]
    assert [request.method for request in requests] == ["GET", "POST"]
    payload = json.loads(requests[1].content)
    assert payload["draft"] is True
    assert f"exit_code={rc}" in payload["body"]


@pytest.mark.parametrize(
    ("change", "rc", "has_pr", "opens_draft"),
    [
        ("already on origin rc 11 with branch file", 11, False, True),
        ("already on origin rc 0 with pr file", 0, True, False),
        ("already on origin rc 0 without pr file", 0, False, True),
    ],
)
def test_head_already_on_origin_makes_no_second_push(
    checkout: tuple[Path, str, Mock],
    rc: int,
    *,
    has_pr: bool,
    opens_draft: bool,
    pulls: Mock,
) -> None:
    workspace, base, remote = checkout
    run, ready = launched_run(workspace, base)
    (workspace / "work.txt").write_text("work\n")
    tip = commit(workspace, OWN_SUBJECT)
    git(workspace, "push", "origin", REF)
    run.files.write("head", tip)
    run.files.write("branch", BRANCH)
    if has_pr:
        run.files.write("pr", "31\n")
    pulls.configure_mock(side_effect=replies(""))

    assert completion.finish(run, ready, None, rc) == rc

    assert not any(call.args[1] == "push" for call in remote.call_args_list)
    requests = [call.args[0] for call in pulls.call_args_list]
    assert [request.method for request in requests] == (
        ["GET", "POST"] if opens_draft else []
    )
    log = run.files.path("log").read_text() if run.files.path("log").exists() else ""
    if rc == 0:
        assert "fault publication:" not in log
    else:
        assert "fault publication: nothing to publish\n" in log
    assert ("draft pull request: opened 31\n" in log) is opens_draft


@pytest.mark.parametrize(
    ("change", "rc"), [("scan refused rc 0", 0), ("scan refused rc 9", 9)]
)
def test_refused_scan_keeps_head_local_with_reason_logged(
    checkout: tuple[Path, str, Mock],
    rc: int,
    pulls: Mock,
) -> None:
    workspace, base, remote = checkout
    origin = workspace.parent / "origin"
    run, ready = launched_run(workspace, base)
    (workspace / "secret.txt").write_text("host-x\n")
    tip = commit(workspace, "add secret")
    pulls.configure_mock(side_effect=replies(""))

    assert completion.finish(run, ready, None, rc) == rc

    assert not any(call.args[1] == "push" for call in remote.call_args_list)
    assert not git(origin, "for-each-ref", REF)
    assert not run.files.path("pr").exists()
    assert pulls.call_args_list == []
    log = run.files.path("log").read_text()
    assert (
        f"fault publication: {FOUND} in commit {tip[:7]} (rule tailnet-host-1)\n" in log
    )


@pytest.mark.parametrize(
    "change", ["start ref already published", "republish separate"]
)
def test_start_ref_already_published_cases(
    checkout: tuple[Path, str, Mock],
    change: str,
    pulls: Mock,
) -> None:
    workspace, base, remote = checkout
    origin = workspace.parent / "origin"
    run, ready = launched_run(workspace, base, start_ref=START_REF)
    (workspace / "work.txt").write_text("work\n")
    tip = commit(workspace, "fix: finish topic work")
    run.files.write("head", tip)
    if change == "start ref already published":
        git(workspace, "push", "origin", f"HEAD:{START_REF}")
        run.files.write("branch", "topic")
        pulls.configure_mock(side_effect=replies(""))
        assert completion.finish(run, ready, None, 11) == 11
        assert not any(call.args[1] == "push" for call in remote.call_args_list)
        log = run.files.path("log").read_text()
        assert "fault publication: nothing to publish\n" in log
        assert "draft pull request: opened 31\n" in log
    else:
        git(workspace, "push", "origin", f"HEAD:{REF}")
        run.files.write("branch", BRANCH)
        assert completion.finish(run, ready, None, 12) == 12
        assert not any(call.args[1] == "push" for call in remote.call_args_list)
        assert git(origin, "rev-parse", REF) == tip
        assert not run.files.path("log").exists()
        assert pulls.call_args_list == []


@pytest.mark.parametrize("change", ["replayed republish"])
def test_replayed_republish_keeps_published_head(
    checkout: tuple[Path, str, Mock], pulls: Mock
) -> None:
    workspace, base, remote = checkout
    run, _ready = launched_run(workspace, base, start_ref=START_REF)
    (workspace / "work.txt").write_text("work\n")
    local = commit(workspace, "topic work")

    upstream = workspace.parent / "clone"
    git(upstream, "fetch", "origin", START_REF)
    git(upstream, "switch", "--detach", "FETCH_HEAD")
    (upstream / "upstream.txt").write_text("upstream\n")
    moved = commit(upstream, "advance topic")
    git(upstream, "push", "origin", f"HEAD:{START_REF}")
    git(upstream, "fetch", str(workspace), REF)
    git(
        upstream,
        "-c",
        "user.name=Example",
        "-c",
        "user.email=example@example.com",
        "cherry-pick",
        "FETCH_HEAD",
    )
    replayed = git(upstream, "rev-parse", "HEAD")
    git(upstream, "push", "origin", f"HEAD:{START_REF}")
    run.files.write("head", replayed)
    run.files.write("branch", "topic")
    run.files.write("log", f"republish: replayed onto {moved[:12]} and pushed\n")
    pulls.configure_mock(side_effect=replies(""))

    assert git(workspace, "rev-parse", "HEAD") == local != replayed
    rescue.on_fault(run, workspace, 0)

    assert run.files.path("head").read_text() == replayed
    assert "fault publication:" not in run.files.path("log").read_text()
    assert not any(call.args[1] == "push" for call in remote.call_args_list)
    assert pulls.call_args_list == []
    assert not run.files.path("pr").exists()


@pytest.mark.parametrize("change", ["earlier start ref publication"])
def test_run_end_advances_earlier_published_start_ref(
    checkout: tuple[Path, str, Mock], pulls: Mock
) -> None:
    workspace, base, remote = checkout
    run, _ready = launched_run(workspace, base, start_ref=START_REF)
    (workspace / "first.txt").write_text("first\n")
    first = commit(workspace, "first topic commit")
    assert rescue.publish(run, workspace) == "published"
    assert run.files.path("branch").read_text() == "topic"
    (workspace / "later.txt").write_text("later\n")
    tip = commit(workspace, "later topic commit")
    pulls.configure_mock(side_effect=replies(""))

    rescue.on_fault(run, workspace, 0)

    assert git(workspace.parent / "origin", "rev-parse", START_REF) == tip
    assert run.files.path("head").read_text() == tip
    assert [
        call.args[-1] for call in remote.call_args_list if call.args[1] == "push"
    ] == [
        f"{first}:{START_REF}",
        f"{tip}:{START_REF}",
    ]


def interrupt(_number: int, _frame: object) -> None:
    """Stand in for the supervisor's SIGTERM handler."""
    raise state.RunInterruptedError


def stop_when_committed(
    run: state.Run, committed: Path, target: str, failures: list[str]
) -> None:
    """Stop the run once it has committed and recorded its group, or note why not."""
    deadline = time.monotonic() + STOP_WAIT
    try:
        while not committed.exists():
            if time.monotonic() > deadline:
                failures.append("the harness never reported its commit")
                return
            time.sleep(0.05)
        while True:
            try:
                group = process_group.read_record(run.files)
                break
            except FileNotFoundError, process_group.Invalid:
                if time.monotonic() > deadline:
                    failures.append("the run group record never became readable")
                    return
                time.sleep(0.05)
        if target == "host":
            os.kill(os.getpid(), signal.SIGTERM)
        else:
            process_group.kill_recorded(run.files, group)
    except (OSError, process_group.Invalid, subprocess.SubprocessError) as exc:
        failures.append(f"the stopper raised {exc!r}")


@pytest.mark.parametrize("change", [""])
@pytest.mark.parametrize(
    ("trap", "target"),
    [("", "group"), ("trap '' TERM; ", "group"), ("", "host")],
)
def test_stopped_run_publishes_commit(
    checkout: tuple[Path, str, Mock],
    monkeypatch: pytest.MonkeyPatch,
    pulls: Mock,
    trap: str,
    target: str,
) -> None:
    workspace, base, _ = checkout
    origin = workspace.parent / "origin"
    committed = workspace.parent / "committed"
    run, ready = launched_run(workspace, base)
    run.files.write("prompt", "example\n")
    script = (
        f"{trap}echo work > work.txt && git add work.txt && "
        "git -c user.name=agent -c user.email=agent@example.invalid "
        f"commit -q --no-gpg-sign -m 'build work' && touch {committed} && sleep 60"
    )
    value = Mock(env={}, detail=None)
    monkeypatch.setattr(
        harness.preflight, "resolve_harness", constant((value, "/bin/sh"))
    )
    monkeypatch.setattr(harness, "harness_command", constant(("/bin/sh", "-c", script)))
    pulls.configure_mock(side_effect=replies(""))

    failures: list[str] = []

    handlers = {number: signal.getsignal(number) for number in process_group.INTERRUPTS}
    stopper = threading.Thread(
        target=stop_when_committed, args=(run, committed, target, failures)
    )
    stopper.start()
    ended = 1
    try:
        with ExitStack() as stack, process_group.defer_signals():
            signal.signal(signal.SIGTERM, interrupt)
            try:
                ended = push.run(run, ready, stack, harness.run_harness)
            except state.RunInterruptedError:
                ended = 143
        stopper.join()
    finally:
        # Cleanup reinstalls the signal ignores; put pytest's handlers back last.
        for number, handler in handlers.items():
            signal.signal(number, handler)
    assert failures == []
    assert {
        number: signal.getsignal(number) for number in process_group.INTERRUPTS
    } == handlers
    tip = git(workspace, "rev-parse", REF)

    assert completion.finish(run, ready, None, ended) == ended

    assert ended == (137 if trap else 143)
    assert git(origin, "rev-parse", REF) == tip
