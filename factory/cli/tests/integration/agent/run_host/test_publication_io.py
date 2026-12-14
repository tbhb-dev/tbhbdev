"""Host orchestration with fake credentials and disposable launch processes."""

import dataclasses
import io
import json
import subprocess
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import ANY, Mock, call

import httpx2
import pytest
from run_host_fixtures import (
    HOST_FIXTURES,
    PUSH_RUN,
    HostRuntime,
    preparation,
)

from tbhbdev.agent import (
    credentials,
    process_group,
    push,
    review_post,
    runfiles,
)
from tbhbdev.agent.model import (
    Harness,
    Invalid,
    Profile,
)
from tbhbdev.agent.run_host import execution as host_execution
from tbhbdev.agent.run_host import harness as host_harness
from tbhbdev.agent.run_host import preflight as host_preflight
from tbhbdev.agent.run_host import publication as host_publication
from tbhbdev.agent.run_host import republish as host_republish
from tbhbdev.agent.run_host import state
from tbhbdev.identity import dispatcher as identity_dispatcher
from tbhbdev.identity import records as identity_records
from tbhbdev.pull_request.draft import DRAFT
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import (
    commit,
    constant,
    git,
    make_run,
    repository,
)

__all__ = ["pytestmark"]

pytestmark = HOST_FIXTURES


@pytest.mark.parametrize(
    ("harness", "model", "versioned_harness"),
    [
        (Harness.CODEX, "gpt-6.2-sol", "codex:0.171.0"),
        (Harness.CLAUDE, "claude-opus-5-5", "claude-code:2.1.316"),
        (Harness.AGY, "gemini-3.8-flash-low", "antigravity:1.4.12"),
    ],
)
def test_review_posts_the_identity_recorded_at_session_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    harness: Harness,
    model: str,
    versioned_harness: str,
) -> None:
    run = make_run(
        tmp_path,
        profile="review",
        commit="a" * 40,
        harness=harness.value,
        model=model,
        reason="review",
        timeout=60,
        claude_profile="primary" if harness is Harness.CLAUDE else None,
    )
    prepared = preparation(run)
    workspace = Path(prepared.paths.worktree)
    git(workspace, "init")
    git(
        workspace,
        "remote",
        "add",
        "origin",
        "https://github.com/tbhb-dev/example-repo.git",
    )
    directory = workspace / ".git" / "tbhbdev-state"
    directory.mkdir()
    launch = identity_records.sha256_64(run.files.name)
    session = "01a19ebf-adec-7210-8ba8-550921c2b924"
    (directory / "launch.json").write_text(
        json.dumps({"run": launch, "started_at": "2026-12-06T05:02:52Z"})
    )

    transcript = tmp_path / "transcript.jsonl"
    event: dict[str, object] = {
        "hook_event_name": "SessionStart",
        "source": "startup",
        "model": model,
        "cwd": str(workspace),
        "session_id": session,
        "transcript_path": str(transcript),
    }
    env: dict[str, str] = {}
    if harness is Harness.CODEX:
        transcript.write_text(
            json.dumps(
                {
                    "type": "session_meta",
                    "payload": {
                        "id": session,
                        "cli_version": "0.171.0",
                        "source": "exec",
                    },
                }
            )
            + "\n"
        )
    elif harness is Harness.CLAUDE:
        env = {"CLAUDE_CODE_EXECPATH": "/example/claude/versions/2.1.316"}
    else:
        event = {
            "conversationId": session,
            "workspacePaths": [str(workspace)],
            "artifactDirectoryPath": str(tmp_path / "brain" / session),
            "modelName": model,
        }
        env = {"ANTIGRAVITY_LS_VERSION": "cli-1.4.12"}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))
    hook = "antigravity" if harness is Harness.AGY else harness.value
    assert identity_dispatcher.cmd_record(hook, env) == 0

    (directory / "review-7.md").write_text(
        f"---\npr: 7\ncommit_id: '{run.request.commit}'\nevent: COMMENT\n---\n"
        "## Summary\n\nThe change preserves existing behavior.\n\n"
        "## Verification\n\n- Read the diff.\n"
    )
    run.files.write(
        "out.final", f"Review complete.\nVERDICT: GO {run.request.commit}\n"
    )
    monkeypatch.setattr(credentials, "review_post_token", Mock(return_value="fake"))
    monkeypatch.setattr(review_post, "host_gitleaks", constant("gitleaks"))
    monkeypatch.setattr(review_post.review_doc, "scan_post", Mock())
    post = Mock(return_value={"id": 8})
    monkeypatch.setattr(review_post, "api", post)
    assert review_post.posted(run, prepared), (
        run.files.path("log").exists() and run.files.path("log").read_text()
    )
    post.assert_called_once_with("POST", ANY, "fake", ANY)
    trailer = post.call_args.args[3]["body"].rstrip().splitlines()[-1]
    assert trailer.startswith("Generated-by: LLM ")
    assert f"harness={versioned_harness};" in trailer
    assert f"run={launch};" in trailer
    assert f"session={identity_records.sha256_64(session)};" in trailer


@pytest.mark.parametrize(
    ("profile", "rc", "preflight_only", "uncertain", "posted", "should_post"),
    [
        (Profile.REVIEW, 0, False, False, True, True),
        (Profile.REVIEW, 0, False, False, False, True),
        (Profile.REVIEW, 7, False, False, True, False),
        (Profile.REVIEW, 0, True, False, True, False),
        (Profile.REVIEW, 0, False, True, True, False),
        (Profile.BUILD, 0, False, False, True, False),
    ],
)
def test_execute_posts_only_after_a_successful_review(  # noqa: PLR0913
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: Profile,
    rc: int,
    *,
    preflight_only: bool,
    uncertain: bool,
    posted: bool,
    should_post: bool,
) -> None:
    commit = "a" * 40 if profile is Profile.REVIEW else None
    run = make_run(tmp_path, profile=profile.value, commit=commit)
    prepared = preparation(run)
    monkeypatch.setattr(host_preflight, "preflight", Mock())
    monkeypatch.setattr(process_group, "prepare", Mock(return_value=prepared))

    def harness(*_args: object, **_kwargs: object) -> int:
        run.files.uncertain = uncertain
        return rc

    finish_harness = Mock(side_effect=harness)
    monkeypatch.setattr(host_harness, "run_harness", finish_harness)

    def record_review(actual: state.Run, ready: state.Prepared) -> bool:
        finish_harness.assert_called_once()
        assert actual is run
        assert ready is prepared
        assert Path(ready.paths.worktree).is_dir()
        assert not run.files.path("exit_code").exists()
        return posted

    post = Mock(side_effect=record_review)
    monkeypatch.setattr(review_post, "posted", post)
    expected = 10 if uncertain or (should_post and not posted) else rc
    assert (
        host_execution.execute(run, "example", preflight_only=preflight_only)
        == expected
    )
    assert post.call_count == int(should_post)
    assert run.files.path("exit_code").read_text() == f"{expected}\n"
    if uncertain:
        assert (
            "review not posted: harness shutdown unconfirmed"
            in run.files.path("log").read_text()
        )


@pytest.mark.parametrize(
    ("failure", "rc", "log"),
    [
        (None, 10, "review not posted: the draft frontmatter is nested too deeply\n"),
        (RuntimeError("private"), 10, "review not posted: RuntimeError\n"),
        (TimeoutError("private"), 10, "review not posted: TimeoutError\n"),
        (
            subprocess.TimeoutExpired(["private"], 20),
            10,
            "review not posted: TimeoutExpired\n",
        ),
        (state.RunInterruptedError(), 143, None),
    ],
    ids=["nested-yaml", "unexpected", "timeout", "subprocess-timeout", "signal"],
)
def test_review_post_failure_sets_the_completion_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception | None,
    rc: int,
    log: str | None,
) -> None:
    run = make_run(tmp_path, profile=Profile.REVIEW.value, commit="a" * 40)
    prepared = preparation(run)
    monkeypatch.setattr(host_preflight, "preflight", Mock())
    monkeypatch.setattr(process_group, "prepare", Mock(return_value=prepared))
    monkeypatch.setattr(host_harness, "run_harness", Mock(return_value=0))
    run.files.write("out.final", f"VERDICT: GO {run.request.commit}\n")
    if failure is None or isinstance(failure, TimeoutError):
        directory = Path(prepared.paths.worktree) / ".git" / "tbhbdev-state"
        (directory / "sessions").mkdir(parents=True)
        root = identity_records.sha256_64("session")
        (directory / "sessions" / f"{identity_records.hx(root)}.json").write_text(
            json.dumps(
                {
                    "harness": f"{run.request.harness.value}:1.0.0",
                    "root": root,
                    "run": identity_records.sha256_64(run.files.name),
                }
            )
        )
        draft = (
            f"---\npr: 7\ncommit_id: '{run.request.commit}'\nevent: COMMENT\n---\n"
            "## Summary\n\nThe change preserves existing behavior.\n\n"
            "## Verification\n\n- Read the diff.\n"
        )
        if failure is None:
            nested_yaml = "[" * 1000 + "]" * 1000
            draft = draft.replace("pr: 7", f"pr: {nested_yaml}")
        (directory / "review-7.md").write_text(draft)
        monkeypatch.setattr(
            credentials,
            "review_post_token",
            Mock(return_value="fake", side_effect=failure),
        )
    else:
        monkeypatch.setattr(review_post, "posted", Mock(side_effect=failure))

    assert host_execution.execute(run, "example") == rc
    assert run.files.path("exit_code").read_text() == f"{rc}\n"
    assert run.files.path("phase").read_text() == "ended"
    assert runfiles.latest(run.files.root)[run.files.name]["exit_code"] == rc
    assert not run.files.path("review").exists()
    if log is None:
        assert not run.files.path("log").exists()
    else:
        assert run.files.path("log").read_text() == log


@pytest.mark.parametrize(
    ("expect_commit", "harness_result", "published", "start_ref", "pulls", "expected"),
    [
        (True, (0, None), None, None, [], 6),
        (True, (0, "a" * 40), True, None, [{"number": 42}], 0),
        (True, (0, "a" * 40), True, None, [], 11),
        (True, (0, "a" * 40), False, None, [], 9),
        (True, (0, "a" * 40), None, None, [], 9),
        (True, (0, "a" * 40), True, "refs/heads/topic", [{"number": 42}], 0),
        (True, (0, "a" * 40), False, "refs/heads/topic", [], 9),
        (True, (0, "a" * 40), None, "refs/heads/topic", [], 9),
        (True, (4, "a" * 40), None, None, [], 4),
        (True, (4, "a" * 40), False, "refs/heads/topic", [], 4),
        (False, (0, None), None, None, [], 0),
    ],
)
def test_execute_checks_required_build_results(  # noqa: PLR0913, PLR0917
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    expect_commit: bool,
    harness_result: tuple[int, str | None],
    published: bool | None,
    start_ref: str | None,
    pulls: list[dict[str, int]],
    expected: int,
) -> None:
    run = make_run(tmp_path, expect_commit=expect_commit)
    run.request = dataclasses.replace(run.request, start_ref=start_ref)
    prepared = dataclasses.replace(preparation(run), auth_before="example-before")
    HostRuntime(run, prepared, None).patch(monkeypatch)
    origin_contains = Mock(return_value=published)
    monkeypatch.setattr(host_publication, "origin_contains", origin_contains)
    republish = Mock(wraps=host_republish.republish)
    monkeypatch.setattr(host_republish, "republish", republish)
    fresh = "example-fresh"
    mint = Mock(return_value=fresh)
    monkeypatch.setattr(credentials, "github_token", mint)
    url = "https://api.github.com/repos/tbhb-dev/example-repo/pulls"
    lookup = Mock(
        return_value=httpx2.Response(
            200, json=pulls, request=httpx2.Request("GET", url)
        )
    )
    monkeypatch.setattr(httpx2, "get", lookup)

    def publish(*_args: object) -> int:
        origin_contains.assert_not_called()
        status, recorded_head = harness_result
        if recorded_head is not None:
            run.files.write("head", recorded_head)
        return status

    monkeypatch.setattr(push, "run", publish)
    assert host_execution.execute(run, "example") == expected
    assert run.files.path("exit_code").read_text() == f"{expected}\n"
    end = runfiles.latest(run.files.root)["example"]
    assert end["exit_code"] == expected
    log = run.files.path("log")
    message = "no new commit: the build required one (--expect-commit)\n"
    assert (log.exists() and message in log.read_text().splitlines(keepends=True)) is (
        expected == 6
    )
    branch = start_ref.removeprefix("refs/heads/") if start_ref else "agent/example"
    if expected == 9:
        assert "push failed: run never pushed" in log.read_text()
        assert str(end["end_reason"]).startswith("push failed: run never pushed")
    if expected == 11:
        assert f"no pull request: {branch} is pushed but has none\n" in log.read_text()
    branch_file = run.files.path("branch")
    pr_file = run.files.path("pr")
    if published:
        assert branch_file.read_text() == branch
        lookup.assert_called_once_with(
            url,
            params={"head": f"tbhb-dev:{branch}", "state": "all", "per_page": 1},
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {fresh}",
            },
            timeout=20,
            verify=ANY,
        )
    else:
        assert not branch_file.exists()
        mint.assert_not_called()
        lookup.assert_not_called()
    if pulls:
        assert pr_file.read_text() == "42"
    else:
        assert pr_file.exists() is (expected == 11)
    should_republish = (
        expect_commit
        and harness_result[0] == 0
        and harness_result[1] is not None
        and published is False
        and start_ref is not None
    )
    assert republish.call_count == int(should_republish)


@pytest.mark.parametrize(
    "case",
    [
        (httpx2.ConnectError("offline"), "fresh", False, "cannot verify agent/example"),
        (403, "fresh", False, "cannot verify agent/example"),
        (200, Invalid("unavailable"), False, "cannot verify agent/example"),
        (200, None, False, "cannot verify agent/example"),
        (200, "fresh", True, "agent/example is pushed but has none; draft present"),
    ],
    ids=["offline", "forbidden", "mint-failed", "no-token", "draft"],
)
def test_execute_reports_pull_request_verification_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[int | Exception, str | Exception | None, bool, str],
) -> None:
    pull_result, fresh, draft_present, reason = case
    run = make_run(tmp_path, expect_commit=True)
    prepared = dataclasses.replace(preparation(run), auth_before="example-before")
    runtime = HostRuntime(run, prepared, None)
    runtime.patch(monkeypatch)
    if draft_present:
        draft = Path(prepared.paths.worktree) / DRAFT
        draft.parent.mkdir()
        draft.write_text("# Example draft\n")
    commit = "a" * 40
    mint = Mock(side_effect=["earlier", "read-only", fresh])
    monkeypatch.setattr(credentials, "github_token", mint)

    def prepare(*_args: object) -> state.Prepared:
        credentials.deliver(run.request, run.settings, run.tmpdir)
        return prepared

    monkeypatch.setattr(process_group, "prepare", prepare)

    def publish(*_args: object) -> int:
        mint.assert_called_once_with(run.request, run.settings.credentials[0])
        run.files.write("head", commit)
        return 0

    monkeypatch.setattr(push, "run", publish)
    ref = {"ref": "refs/heads/agent/example", "object": {"sha": commit}}
    url = "https://api.github.com/repos/tbhb-dev/example-repo"
    ref_request = httpx2.Request("GET", f"{url}/git/ref/heads/agent/example")
    response = (
        pull_result
        if isinstance(pull_result, Exception)
        else httpx2.Response(
            pull_result, json=[], request=httpx2.Request("GET", f"{url}/pulls")
        )
    )
    lookup = Mock(
        side_effect=[httpx2.Response(200, json=ref, request=ref_request), response]
    )
    monkeypatch.setattr(httpx2, "get", lookup)

    assert host_execution.execute(run, "example") == 11
    assert run.files.path("exit_code").read_text() == "11\n"
    assert run.files.path("branch").read_text() == "agent/example"
    pr = run.files.path("pr").read_text()
    assert pr == ("unknown" if reason.startswith("cannot verify") else "none")
    assert f"no pull request: {reason}\n" in run.files.path("log").read_text()
    request, account = run.request, run.settings.credentials[0]
    assert mint.call_args_list == [
        call(request, account),
        call(request, account, build_permissions=credentials.PULL_REQUESTS_PERMISSIONS),
        call(request, account, build_permissions=credentials.PUSH_PERMISSIONS),
    ]
    assert lookup.call_count == (2 if isinstance(fresh, str) else 1)
    if isinstance(fresh, str):
        assert lookup.call_args.kwargs["headers"]["Authorization"] == f"Bearer {fresh}"


BRANCH_REF = "refs/heads/agent/example"


@pytest.mark.parametrize(
    ("result", "token", "tip"),
    [
        ((200, {"ref": BRANCH_REF, "object": {"sha": "a" * 40}}), "fake", "a" * 40),
        ((200, {"ref": BRANCH_REF, "object": {"sha": "invalid"}}), None, None),
        ((200, {"ref": BRANCH_REF}), None, None),
        ((200, {"ref": f"{BRANCH_REF}-other"}), None, None),
        ((200, []), None, None),
        ((404, {}), None, ""),
        ((403, {}), None, None),
        (httpx2.ConnectError("offline"), None, None),
    ],
)
def test_origin_tip_reads_the_run_branch_over_https(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    result: tuple[int, object] | Exception,
    token: str | None,
    tip: str | None,
) -> None:
    run = make_run(tmp_path)
    repository = run.request.repo.removeprefix("github.com/")
    url = f"https://api.github.com/repos/{repository}/git/ref/heads/agent/example"
    if isinstance(result, Exception):
        lookup = Mock(side_effect=result)
    else:
        status, body = result
        response = httpx2.Response(
            status, json=body, request=httpx2.Request("GET", url)
        )
        lookup = Mock(return_value=response)
    monkeypatch.setattr(httpx2, "get", lookup)
    monkeypatch.setattr(credentials, "fetch_token", Mock(return_value=token))
    assert host_publication.origin_tip(run) == tip
    headers = {"Accept": "application/vnd.github+json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    lookup.assert_called_once_with(url, headers=headers, timeout=20, verify=ANY)


def test_execute_rejects_a_stale_head_when_requiring_a_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path, expect_commit=True)
    _, clone = repository(tmp_path / "repo")
    git(clone, "switch", "-c", "agent/example")
    prepared = preparation(run)
    prepared = dataclasses.replace(
        prepared,
        paths=dataclasses.replace(prepared.paths, worktree=str(clone)),
        auth_before="example-before",
    )
    HostRuntime(run, prepared, None).patch(monkeypatch)
    monkeypatch.setattr(host_harness, "run_harness", constant(0))
    monkeypatch.setattr(push, "run", PUSH_RUN)
    run.files.write("head", "a" * 40)

    assert host_execution.execute(run, "example") == 6
    assert run.files.path("exit_code").read_text() == "6\n"
    assert "no new commit: the build required one (--expect-commit)" in (
        run.files.path("log").read_text().splitlines()
    )
    assert not run.files.path("head").exists()


@pytest.mark.parametrize(
    "case",
    [
        (None, 200, {}, None),
        ("", 200, {}, False),
        ("a" * 40, 200, {}, True),
        ("b" * 40, 200, {"status": "ahead"}, True),
        ("b" * 40, 200, {"status": "diverged"}, False),
        ("b" * 40, 200, [], None),
        ("b" * 40, 404, {}, False),
        ("b" * 40, 403, {}, None),
    ],
)
def test_origin_contains_recorded_commit(
    monkeypatch: pytest.MonkeyPatch, case: tuple[str | None, int, object, bool | None]
) -> None:
    tip, status, body, expected = case
    run = Mock(spec=state.Run)
    response = httpx2.Response(
        status, json=body, request=httpx2.Request("GET", "https://example.test")
    )
    lookup = Mock(return_value=response)
    monkeypatch.setattr(host_publication, "origin_tip", Mock(return_value=tip))
    monkeypatch.setattr(host_publication, "github_get", lookup)
    commit = "a" * 40
    assert host_publication.origin_contains(run, commit) is expected
    if tip and tip != commit:
        lookup.assert_called_once_with(run, f"compare/{commit}...{tip}?per_page=1")
    else:
        lookup.assert_not_called()


def test_a_scratch_run_that_commits_nothing_ends_with_exit_code_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path, profile="scratch", repo="")
    monkeypatch.setattr(
        host_publication, "origin_contains", Mock(side_effect=AssertionError)
    )
    assert host_publication.require_commit(run, preparation(run), 0) == 0
    assert not run.files.path("head").exists()


def test_a_no_expect_commit_run_with_an_unpushed_commit_ends_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path, expect_commit=False)
    run.files.write("head", "a" * 40)
    monkeypatch.setattr(host_publication, "origin_contains", Mock(return_value=False))
    assert host_publication.require_commit(run, preparation(run), 0) == 9
    assert "push failed" in run.files.path("log").read_text()


@pytest.mark.parametrize(
    "case",
    [
        ("ci_fix", "out.final", "Runner mirror is unreachable; stopping.\n", None, 0),
        ("ci_fix", "out", "Runner mirror is unreachable; stopping.\n", None, 0),
        ("ci_fix", "out.final", "   \n", None, host_publication.NO_COMMIT),
        ("ci_fix", None, None, None, host_publication.NO_COMMIT),
        (
            None,
            "out.final",
            "Stopped without committing.\n",
            None,
            host_publication.NO_COMMIT,
        ),
        (
            "ci_fix",
            "out.final",
            "Commit refused.\n",
            "tracked",
            host_publication.NO_COMMIT,
        ),
        (
            "ci_fix",
            "out",
            "Stopped without committing.\n",
            "untracked",
            host_publication.NO_COMMIT,
        ),
    ],
    ids=[
        "ci_fix-out.final",
        "ci_fix-out",
        "ci_fix-blank",
        "ci_fix-no-output",
        "build-with-output",
        "ci_fix-modified",
        "ci_fix-untracked",
    ],
)
def test_require_commit_allows_only_clean_ci_fix_with_stated_reason(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str | None, str | None, str | None, str | None, int],
) -> None:
    role, suffix, content, edited_file, expected = case
    run = make_run(tmp_path, role=role, expect_commit=True)
    _, clone = repository(tmp_path / "repo")
    prepared = preparation(run)
    prepared = dataclasses.replace(
        prepared, paths=dataclasses.replace(prepared.paths, worktree=str(clone))
    )
    if edited_file is not None:
        (clone / edited_file).write_text("unfinished edits\n")
    if suffix is not None and content is not None:
        run.files.write(suffix, content)
    monkeypatch.setattr(
        host_publication, "origin_contains", Mock(side_effect=AssertionError)
    )
    assert host_publication.require_commit(run, prepared, 0) == expected
    assert not run.files.path("head").exists()
    if edited_file is not None:
        assert "unfinished edits present" in run.files.path("log").read_text()


def test_require_commit_rejects_ci_fix_when_worktree_head_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path, role="ci_fix", expect_commit=True)
    _, clone = repository(tmp_path / "repo")
    (clone / ".git" / "HEAD").write_text("ref: refs/heads/missing\n")
    base_prepared = preparation(run)
    prepared = dataclasses.replace(
        base_prepared,
        paths=dataclasses.replace(base_prepared.paths, worktree=str(clone)),
    )
    run.files.write("out.final", "Runner mirror is unreachable; stopping.\n")
    monkeypatch.setattr(
        host_publication, "origin_contains", Mock(side_effect=AssertionError)
    )
    assert (
        host_publication.require_commit(run, prepared, 0) == host_publication.NO_COMMIT
    )
    assert "cannot check for unfinished edits" in run.files.path("log").read_text()


@pytest.mark.parametrize(
    ("hook_status", "expected"),
    [
        (None, "git push failed"),
        (0, "git push failed"),
        (1, "the guard refused git push"),
    ],
)
def test_require_commit_reports_the_failed_push(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    hook_status: int | None,
    expected: str,
) -> None:
    run = make_run(tmp_path, expect_commit=True)
    prepared = preparation(run)
    run.files.write("head", "a" * 40)
    trace: list[dict[str, object]] = [
        {"event": "def_repo", "worktree": prepared.paths.worktree},
        {"event": "cmd_name", "name": "push"},
    ]
    if hook_status is not None:
        trace.extend(
            (
                {"event": "child_start", "hook_name": "pre-push", "child_id": 1},
                {"event": "child_exit", "child_id": 1, "code": hook_status},
            )
        )
    trace.append({"event": "exit", "code": 1})
    events = "".join(json.dumps({"sid": "example", **row}) + "\n" for row in trace)
    # A process can be stopped before it finishes writing a trace record.
    (run.tmpdir / "git.trace").write_text(events + '{"event":')
    monkeypatch.setattr(host_publication, "origin_contains", Mock(return_value=False))

    assert host_publication.require_commit(run, prepared, 0) == host_publication.NO_PUSH
    assert f"push failed: {expected}" in run.files.path("log").read_text()


@pytest.mark.parametrize("rc", [0, 124])
def test_execute_reports_a_timed_out_affected_tests_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rc: int
) -> None:
    run = make_run(tmp_path, expect_commit=True)
    run.files.write("head", "a" * 40)
    monkeypatch.setattr(push, "run", Mock(return_value=rc))
    status = "started" if rc else "timed out"
    run.files.write("log", f"preflight: affected-tests {status}\n")
    monkeypatch.setattr(host_publication, "origin_contains", Mock(return_value=False))

    expected = rc or host_publication.NO_PUSH
    with ExitStack() as stack:
        assert host_execution.run_and_check(run, preparation(run), stack) == expected
    assert "affected-tests timed out" in str(run.end_reason)


@pytest.mark.parametrize("landed", [True, False])
def test_require_commit_checks_the_commit_the_run_pushed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, landed: bool
) -> None:
    run = make_run(tmp_path, expect_commit=True)
    _, clone = repository(tmp_path / "repo")
    git(clone, "switch", "-c", "agent/example")
    base = git(clone, "rev-parse", "HEAD").strip()
    run.files.write("base", base)
    (clone / "tracked").write_text("build\n")
    built = commit(clone, "build").strip()
    run.files.write("head", built)
    git(clone, "reset", "--hard", base)
    (clone / "tracked").write_text("fix\n")
    pushed = commit(clone, "fix").strip()
    prepared = preparation(run)
    prepared = dataclasses.replace(
        prepared, paths=dataclasses.replace(prepared.paths, worktree=str(clone))
    )

    def contains(_run: state.Run, commit: str) -> bool:
        return landed and commit == pushed

    monkeypatch.setattr(host_publication, "origin_contains", contains)
    monkeypatch.setattr(
        host_publication, "require_pull_request", constant(0), raising=True
    )

    assert host_publication.require_commit(run, prepared, 0) == (0 if landed else 9)
    assert run.files.path("head").read_text().strip() == (pushed if landed else built)


@pytest.mark.parametrize("landed", [True, False, None])
def test_require_commit_finds_the_pushed_tip_below_a_local_stack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, landed: bool | None
) -> None:
    run = make_run(
        tmp_path,
        expect_commit=True,
        start_ref="refs/heads/topic",
        fetch_refs=["refs/heads/topic"],
    )
    _, clone = repository(tmp_path / "repo")
    git(clone, "switch", "-c", "agent/example")
    git(clone, "branch", "topic")
    git(clone, "push", "origin", "topic")
    prepared = preparation(run)
    prepared = dataclasses.replace(
        prepared, paths=dataclasses.replace(prepared.paths, worktree=str(clone))
    )

    def harness(*_args: object) -> int:
        git(clone, "switch", "topic")
        (clone / "tracked").write_text("fix\n")
        commit(clone, "fix")
        git(clone, "push", "origin", "topic")
        git(clone, "switch", "-c", "stacked")
        (clone / "tracked").write_text("stacked\n")
        commit(clone, "stacked")
        return 0

    with ExitStack() as stack:
        assert PUSH_RUN(run, prepared, stack, harness) == 0
    pushed = git(clone, "rev-parse", "topic")
    stacked = git(clone, "rev-parse", "stacked")
    head = run.files.path("head")
    assert head.read_text().strip() == stacked

    def contains(_run: state.Run, tip: str) -> bool | None:
        return landed if tip == pushed else False

    lookup = Mock(side_effect=contains)
    replay = Mock(return_value=None)
    monkeypatch.setattr(host_publication, "origin_contains", lookup)
    monkeypatch.setattr(host_publication, "require_pull_request", constant(0))
    monkeypatch.setattr(host_republish, "republish", replay)

    assert host_publication.require_commit(run, prepared, 0) == (0 if landed else 9)
    assert head.read_text().strip() == (pushed if landed else stacked)
    assert lookup.call_args_list == [call(run, stacked), call(run, pushed)]
    assert replay.call_count == int(landed is False)
    if landed is None:
        assert "cannot verify topic on origin" in (run.files.path("log").read_text())


def test_create_scans_a_review_before_any_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refusal = review_post.review_doc.ReviewError("flagged")
    monkeypatch.setattr(review_post, "host_gitleaks", constant("gitleaks"))
    monkeypatch.setattr(review_post.review_doc, "scan_post", Mock(side_effect=refusal))
    monkeypatch.setattr(review_post, "validate", Mock(return_value=({}, "")))
    request = Mock()
    monkeypatch.setattr(httpx2, "request", request)
    sub = review_post.Submission("github.com/o/r", 7, "", "a" * 40, "stamp", tmp_path)
    with pytest.raises(review_post.review_doc.ReviewError, match="flagged"):
        review_post.create(sub, "minted", Mock())
    request.assert_not_called()


def account_bin(home: str) -> tuple[str, ...]:
    return (f"{home}/.local/bin",)


def reduced_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run-host after a run: a bare PATH, outside a checkout, no mise pins.

    The account's tools live where its login PATH finds them, here
    ``~/.local/bin`` (on the run hosts, /usr/local/bin), and the host search
    path holds none of them.
    """
    home = tmp_path / "home"
    tools = home / ".local" / "bin"
    tools.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    empty = tmp_path / "system"
    empty.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.delenv("MISE_DATA_DIR", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.chdir(outside)
    monkeypatch.setattr(host_tools, "search", constant(str(empty)))
    # Keep the test machine's own /usr/local/bin out of the account's search.
    monkeypatch.setattr(host_tools, "account_path", account_bin)
    return tools


def test_a_review_post_finds_gitleaks_outside_run_hosts_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = reduced_host(tmp_path, monkeypatch)
    gitleaks = tools / "gitleaks"
    gitleaks.write_text("#!/bin/sh\nexit 0\n")
    gitleaks.chmod(0o755)
    scan = Mock(side_effect=SystemExit("refusing the review: flagged"))
    monkeypatch.setattr(
        review_post.review_doc.pr_prose.publish.secret_scan, "scan", scan
    )
    monkeypatch.setattr(review_post, "validate", Mock(return_value=({}, "body")))
    request = Mock()
    monkeypatch.setattr(httpx2, "request", request)
    sub = review_post.Submission("github.com/o/r", 7, "", "a" * 40, "stamp", tmp_path)
    with pytest.raises(review_post.review_doc.ReviewError, match="flagged"):
        review_post.create(sub, "minted", Mock())
    assert scan.call_args.kwargs["gitleaks"] == str(gitleaks)
    request.assert_not_called()


def test_a_review_post_without_gitleaks_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reduced_host(tmp_path, monkeypatch)
    monkeypatch.setattr(review_post, "validate", Mock(return_value=({}, "body")))
    request = Mock()
    monkeypatch.setattr(httpx2, "request", request)
    sub = review_post.Submission("github.com/o/r", 7, "", "a" * 40, "stamp", tmp_path)
    with pytest.raises(review_post.PostRefusedError, match="gitleaks was not found"):
        review_post.create(sub, "minted", Mock())
    request.assert_not_called()


def test_review_host_without_gitleaks_fails_readiness_and_provisioned_host_posts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = reduced_host(tmp_path, monkeypatch)
    codex = tools / "codex"
    codex.write_text("#!/bin/sh\nexit 0\n")
    codex.chmod(0o755)
    run = make_run(tmp_path, profile="review", commit="a" * 40)

    with pytest.raises(Invalid, match="gitleaks was not found"):
        host_preflight.preflight(run)

    installed = (
        tools.parents[1]
        / ".local"
        / "share"
        / "tbhbdev"
        / "gitleaks"
        / "8.30.1"
        / "gitleaks"
    )
    installed.parent.mkdir(parents=True)
    installed.write_text("#!/bin/sh\nexit 0\n")
    installed.chmod(0o755)
    (tools / "gitleaks").symlink_to(installed)

    host_preflight.preflight(run)

    scan = Mock()
    monkeypatch.setattr(
        review_post.review_doc.pr_prose.publish.secret_scan, "scan", scan
    )
    body = (
        "## Summary\n\nThe change preserves existing behavior.\n\n"
        "## Verification\n\n- Read the diff.\n\n"
        f"<!-- tbhb-review v2 {'0' * 64} -->\n"
    )
    monkeypatch.setattr(
        review_post, "validate", Mock(return_value=({"event": "COMMENT"}, body))
    )
    request = Mock(
        return_value=httpx2.Response(
            201,
            json={"id": 99},
            request=httpx2.Request(
                "POST", "https://api.github.com/repos/o/r/pulls/7/reviews"
            ),
        )
    )
    monkeypatch.setattr(httpx2, "request", request)
    sub = review_post.Submission("github.com/o/r", 7, "", "a" * 40, "stamp", tmp_path)

    assert review_post.create(sub, "minted", run) == 99
    assert scan.call_args.kwargs["gitleaks"] == str(installed.resolve())
    request.assert_called_once()
