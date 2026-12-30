"""Exercise run completion through the installed hook command."""

import io
import json
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import httpx2
import pytest

from tbhbdev.agent import host_tools, review_post, run_stop_hook, runfiles
from tbhbdev.agent.run_stop_hook import main
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request import publish as pr_publish
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.review import review, review_doc
from tbhbdev.support import tools as support_tools
from tbhbdev.testing.builders.agent_host_example import (
    commit,
    git,
    repository,
    run_request,
)
from tbhbdev.testing.cue import use_cue

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from pytest_mock import MockerFixture

    from tbhbdev.agent.run_host import state

CLAUDE = {"session_id": "example", "hook_event_name": "Stop", "stop_hook_active": True}
CODEX = {**CLAUDE, "turn_id": "turn", "transcript_path": None}
AGY = {
    "conversationId": "example",
    "hookEventName": "Stop",
    "terminationReason": "NO_TOOL_CALL",
    "continuationActive": True,
}


@pytest.fixture
def run(tmp_path: Path) -> run_stop_hook.StopRun:
    return {
        "profile": "review",
        "workspace": str(tmp_path / "clone"),
        "reference": "refs/heads/agent/example",
        "start": None,
        "counter": str(tmp_path / "stop-count"),
        "log": str(tmp_path / "log"),
    }


@pytest.fixture
def stop(
    run: run_stop_hook.StopRun,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> Callable[[str, Mapping[str, object]], str]:
    def call(harness: str, payload: Mapping[str, object]) -> str:
        monkeypatch.setenv(run_stop_hook.ENV, json.dumps(run))
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        assert main([harness], "tbhbdev run-stop-hook") == 0
        return capsys.readouterr().out

    return call


def test_interactive_stop_never_reads_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(run_stop_hook.ENV, raising=False)
    monkeypatch.setattr("sys.stdin", None)
    assert main(["claude"], "tbhbdev run-stop-hook") == 0


@pytest.mark.parametrize(("harness", "payload"), [("claude", CLAUDE), ("codex", CODEX)])
def test_review_uses_current_reply_and_limits_retries(
    harness: str,
    payload: Mapping[str, object],
    stop: Callable[[str, Mapping[str, object]], str],
    run: run_stop_hook.StopRun,
) -> None:
    for verdict in ("GO", "NO-GO", "BLOCK " + "a" * 40):
        assert (
            stop(
                harness,
                {**payload, "last_assistant_message": f"Done\nVERDICT: {verdict}\n"},
            )
            == ""
        )
    for message in (
        None,
        f"VERDICT: SPLIT {'a' * 40}",
        "Quoted VERDICT: GO\nVERDICT: GONE",
    ):
        result = json.loads(
            stop(harness, {**payload, "last_assistant_message": message})
        )
        assert result["decision"] == "block"
        assert "Finish the review" in result["reason"]
    assert stop(harness, payload) == ""
    assert Path(run["counter"]).read_text() == "3"
    assert (
        "allowing stop after 3 blocks. Finish the review"
        in Path(run["log"]).read_text()
    )


def test_review_without_a_verdict_is_sent_back(
    run: run_stop_hook.StopRun,
    stop: Callable[[str, Mapping[str, object]], str],
) -> None:
    payload = {**CLAUDE, "last_assistant_message": "Done"}
    assert json.loads(stop("claude", payload)) == {
        "decision": "block",
        "reason": "Finish the review and include a VERDICT: GO, VERDICT: BLOCK or "
        "VERDICT: NO-GO line.",
    }
    head = "a" * 40
    run["size_head"] = head
    payload["last_assistant_message"] = f"VERDICT: GO {head}"
    assert json.loads(stop("claude", payload)) == {
        "decision": "block",
        "reason": f"Finish the sizing review with VERDICT: SPLIT {head} "
        f"or VERDICT: OVERRIDE {head} as the final line.",
    }


@pytest.mark.parametrize("profile", ["scratch", "read"])
def test_other_profiles_stop_without_a_verdict(
    profile: str,
    run: run_stop_hook.StopRun,
    stop: Callable[[str, Mapping[str, object]], str],
) -> None:
    run["profile"] = profile
    assert stop("claude", {**CLAUDE, "last_assistant_message": "Done"}) == ""
    assert not Path(run["counter"]).exists()


def test_agy_reads_final_planner_output(
    stop: Callable[[str, Mapping[str, object]], str],
    tmp_path: Path,
) -> None:
    compact = tmp_path / "transcript.jsonl"
    payload = {**AGY, "transcriptPath": str(compact)}
    assert stop("antigravity", {**payload, "terminationReason": "USER_CANCELED"}) == ""
    for incomplete in (AGY, payload):
        assert json.loads(stop("antigravity", incomplete))["decision"] == "continue"
    verdict = '{"type":"PLANNER_RESPONSE","content":"VERDICT: GO"}\n'
    compact.write_text(verdict)
    assert stop("antigravity", payload) == ""
    full = tmp_path / "transcript_full.jsonl"
    full.write_text(verdict + '{"type":"PLANNER_RESPONSE","tool_calls":[]}\n')
    assert json.loads(stop("antigravity", payload))["decision"] == "continue"
    full.write_text(verdict + '{"type":"USER_INPUT","content":"unrelated"}\npartial')
    assert (
        stop("antigravity", {**payload, "terminationReason": "TERMINAL_STEP_TYPE"})
        == ""
    )


def test_build_checks_tracked_changes_and_the_run_branch(
    run: run_stop_hook.StopRun,
    stop: Callable[[str, Mapping[str, object]], str],
    tmp_path: Path,
) -> None:
    _, clone = repository(tmp_path)
    git(clone, "switch", "-c", "agent/example")
    run.update(profile="build", start=git(clone, "rev-parse", "HEAD"))
    assert "commit the result" in json.loads(stop("codex", CODEX))["reason"]
    (clone / "ignored-draft").write_text("untracked")
    start = run["start"]
    run["start"] = None
    assert stop("codex", CODEX) == ""
    (clone / "tracked").write_text("changed")
    git(clone, "add", "tracked")
    assert (
        "commit the intended tracked changes"
        in json.loads(stop("codex", CODEX))["reason"]
    )
    run["start"] = start
    commit(clone, "finished")
    assert stop("codex", CODEX) == ""


def test_build_blocks_an_over_limit_branch_until_the_cap(
    run: run_stop_hook.StopRun,
    stop: Callable[[str, Mapping[str, object]], str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, clone = repository(tmp_path)
    git(clone, "switch", "-c", "agent/example")
    run.update(profile="build", start=git(clone, "rev-parse", "HEAD"))
    commit(clone, "finished")
    calls: list[tuple[str, str]] = []

    def count(base: str, head: str, **_: object) -> run_stop_hook.size_gate.SizeCounts:
        calls.append((base, head))
        return run_stop_hook.size_gate.SizeCounts(558, 400, 600, 1500, "code")

    monkeypatch.setattr(run_stop_hook.size_gate, "size_counts", count)
    monkeypatch.setenv("PR_SIZE_EXEMPT", "")
    for _ in range(run_stop_hook.MAX_BLOCKS):
        reason = json.loads(stop("claude", CLAUDE))["reason"]
        assert "558" in reason
        assert "limit 400" in reason
    assert calls[0] == (run["start"], run["reference"])
    assert stop("claude", CLAUDE) == ""


@pytest.mark.parametrize("exempt", [True, False])
def test_build_over_the_limit_reads_the_repository_variable(
    run: run_stop_hook.StopRun,
    stop: Callable[[str, Mapping[str, object]], str],
    tmp_path: Path,
    mocker: MockerFixture,
    exempt: bool,
) -> None:
    _, clone = repository(tmp_path)
    git(clone, "switch", "-c", "agent/example")
    git(clone, "remote", "set-url", "--push", "origin", "https://github.com/o/r.git")
    run.update(profile="build", start=git(clone, "rev-parse", "HEAD"))
    commit(clone, "finished")

    def count(
        *_: object, env: Mapping[str, str] | None = None, **__: object
    ) -> run_stop_hook.size_gate.SizeCounts:
        failed = None if env and env["PR_SIZE_EXEMPT"] == "api/**" else "code"
        return run_stop_hook.size_gate.SizeCounts(558, 400, 600, 1500, failed)

    mocker.patch.object(run_stop_hook.size_gate, "size_counts", count)
    answer = (0, "api/**\n", "") if exempt else (1, "", "HTTP 403\n")
    done = CompletedProcess([], *answer)
    gh = mocker.patch.object(support_tools, "gh", return_value=done)
    output = stop("claude", CLAUDE)
    if exempt:
        assert output == ""
    else:
        assert json.loads(output)["reason"].endswith(
            "what remains. no exemption from PR_SIZE_EXEMPT: HTTP 403"
        )
    gh.assert_called_once_with(["variable", "get", "PR_SIZE_EXEMPT", "--repo", "o/r"])


def test_build_sizes_a_start_ref_run_from_its_start_excluding_the_default_branch(
    run: run_stop_hook.StopRun,
    stop: Callable[[str, Mapping[str, object]], str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, clone = repository(tmp_path)
    git(clone, "switch", "-c", "agent/example")
    run.update(profile="build", start=git(clone, "rev-parse", "HEAD"))
    commit(clone, "finished")
    calls: list[tuple[str, str, str | None]] = []

    def count(
        base: str, head: str, *, default_ref: str | None = None, **_: object
    ) -> run_stop_hook.size_gate.SizeCounts:
        calls.append((base, head, default_ref))
        return run_stop_hook.size_gate.SizeCounts(12, 400, 12, 1500, None)

    monkeypatch.setattr(run_stop_hook.size_gate, "size_counts", count)
    assert stop("claude", CLAUDE) == ""
    run["default_ref"] = "refs/remotes/origin/main"
    assert stop("claude", CLAUDE) == ""
    assert calls == [
        (run["start"], run["reference"], None),
        (run["start"], run["reference"], "refs/remotes/origin/main"),
    ]


def test_build_allows_an_under_limit_or_unreadable_count(
    run: run_stop_hook.StopRun,
    stop: Callable[[str, Mapping[str, object]], str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, clone = repository(tmp_path)
    git(clone, "switch", "-c", "agent/example")
    run.update(profile="build", start=git(clone, "rev-parse", "HEAD"))
    commit(clone, "finished")
    result = [run_stop_hook.size_gate.SizeCounts(12, 400, 12, 1500, None)]

    def count(base: str, head: str, **_: object) -> run_stop_hook.size_gate.SizeCounts:
        if not result:
            raise run_stop_hook.size_gate.SizeCountError(base + head)
        return result.pop()

    monkeypatch.setattr(run_stop_hook.size_gate, "size_counts", count)
    assert stop("claude", CLAUDE) == ""
    assert stop("claude", CLAUDE) == ""


def test_git_failure_is_actionable_and_counter_failure_allows_stop(
    run: run_stop_hook.StopRun,
    stop: Callable[[str, Mapping[str, object]], str],
) -> None:
    run["profile"] = "build"
    assert "Restore the run worktree" in json.loads(stop("claude", CLAUDE))["reason"]
    Path(run["counter"]).write_text("corrupt")
    assert stop("claude", CLAUDE) == ""


def test_start_ref_run_sizes_against_the_default_branch_when_it_is_known(
    tmp_path: Path,
) -> None:
    _, clone = repository(tmp_path)
    request = run_request(start_ref="refs/heads/topic", fetch_refs=["refs/heads/topic"])
    files = runfiles.RunFiles(tmp_path / "state", "example")
    start = git(clone, "rev-parse", "HEAD")

    def context() -> run_stop_hook.StopRun:
        return run_stop_hook.run_context(request, str(clone), files, tmp_path, start)

    assert context().get("default_ref") == "refs/remotes/origin/main"
    git(clone, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
    assert "default_ref" not in context()


def test_plan_phase_stop_hook_requires_one_markdown_plan(
    run: run_stop_hook.StopRun,
    stop: Callable[[str, Mapping[str, object]], str],
    tmp_path: Path,
) -> None:
    _, clone = repository(tmp_path)
    git(clone, "switch", "-c", "agent/example")
    files = runfiles.RunFiles(tmp_path / "state", "example")
    plans = files.path("plans")
    build_ctx = run_stop_hook.run_context(
        run_request(), str(clone), files, tmp_path, None
    )
    assert build_ctx["counter"] == str(tmp_path / "stop-count")
    assert "plans_dir" not in build_ctx
    plan_ctx = run_stop_hook.plan_context(str(clone), files, tmp_path, plans)
    assert plan_ctx["counter"] == str(tmp_path / "plan-stop-count")
    assert plan_ctx.get("plans_dir") == str(plans)

    run.update(plan_ctx)
    assert (
        "Save exactly one Markdown plan file"
        in (json.loads(stop("claude", CLAUDE))["reason"])
    )
    plans.mkdir()
    (plans / "notes.txt").write_text("notes")
    (plans / "ignored.md").mkdir()
    (plans / "link.md").symlink_to(clone / "tracked")
    assert (
        "Save exactly one Markdown plan file"
        in (json.loads(stop("claude", CLAUDE))["reason"])
    )
    (plans / "a.md").write_text("# Plan A\n")
    (plans / "b.md").write_text("# Plan B\n")
    assert (
        "Leave exactly one Markdown plan file"
        in (json.loads(stop("claude", CLAUDE))["reason"])
    )
    (plans / "b.md").unlink()
    assert stop("claude", CLAUDE) == ""


def test_plan_phase_stop_hook_blocks_dirty_worktree_and_empty_plan(
    run: run_stop_hook.StopRun,
    stop: Callable[[str, Mapping[str, object]], str],
    tmp_path: Path,
) -> None:
    _, clone = repository(tmp_path)
    git(clone, "switch", "-c", "agent/example")
    files = runfiles.RunFiles(tmp_path / "state", "example")
    plans = runfiles.private_dir(files.path("plans"))
    run.update(run_stop_hook.plan_context(str(clone), files, tmp_path, plans))
    (plans / "a.md").write_text("# Plan A\n")
    (clone / "tracked").write_text("dirty\n")
    dirty_reason = json.loads(stop("claude", CLAUDE))["reason"]
    assert "Discard tracked changes" in dirty_reason
    assert "commit" not in dirty_reason.lower()
    git(clone, "checkout", "--", "tracked")
    (plans / "a.md").write_text("  \n")
    assert "Write the plan into" in json.loads(stop("claude", CLAUDE))["reason"]
    (plans / "a.md").write_text("# Plan A\n")
    assert stop("claude", CLAUDE) == ""


def _secret_scanner(flagged: str, scanned: list[str]) -> Callable[..., None]:
    def fake_scan(text: str, what: str, **kwargs: object) -> None:
        assert kwargs["visibility"] == ""
        scanned.append(text)
        found = [
            (index, "tbhb-private-canary")
            for index, line in enumerate(text.splitlines(), 1)
            if flagged in line
        ]
        if found:
            raise secret_scan.FindingRefusal(what, found)

    return fake_scan


def _github_poster(
    head: str, posted: list[tuple[str, str, dict[str, object] | None]]
) -> Callable[..., httpx2.Response]:
    def fake_request(method: str, url: str, **options: object) -> httpx2.Response:
        body = cast("dict[str, object] | None", options.get("json"))
        posted.append((method, url, body))
        data: dict[str, object] = (
            {"state": "open", "head": {"sha": head}} if method == "GET" else {"id": 99}
        )
        return httpx2.Response(
            200 if method == "GET" else 201,
            json=data,
            request=httpx2.Request(method, url),
        )

    return fake_request


def test_review_stop_blocks_a_flagged_draft_and_rewrite_keeps_its_verdict(
    stop: Callable[[str, Mapping[str, object]], str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    use_cue(mocker)
    _, clone = repository(tmp_path)
    head = "a" * 40
    flagged = "example-flagged-text"
    draft = (
        f"---\npr: 7\ncommit_id: '{head}'\nevent: APPROVE\n---\n"
        f"## Summary\n\nThe change quotes {flagged}.\n\n"
        "## Verification\n\n- Read the diff.\n"
    )
    draft_path = clone / ".git" / "tbhbdev-state" / "review-7.md"
    draft_path.parent.mkdir(parents=True)
    draft_path.write_text(draft)

    scanned: list[str] = []
    mocker.patch.object(pr_tools, "find_tool", return_value="gitleaks")
    mocker.patch.object(host_tools, "account_tool", return_value="gitleaks")
    mocker.patch.object(
        pr_publish.secret_scan, "scan", side_effect=_secret_scanner(flagged, scanned)
    )

    monkeypatch.chdir(clone)
    assert review.main(["check", "7", "--no-lint"], "tbhbdev review") == 1
    err = capsys.readouterr().err
    assert ":8: gitleaks: rule tbhb-private-canary" in err
    assert flagged not in err

    payload = {**CODEX, "last_assistant_message": f"Done\nVERDICT: GO {head}\n"}
    blocked = json.loads(stop("codex", payload))
    assert blocked["decision"] == "block"
    assert "gitleaks: rule tbhb-private-canary" in blocked["reason"]
    assert "line 8" in blocked["reason"]
    assert flagged not in blocked["reason"]

    def forbidden(*_args: object, **_kwargs: object) -> httpx2.Response:
        raise AssertionError

    monkeypatch.setattr(httpx2, "request", forbidden)
    stamp = "Generated-by: LLM harness=codex;model=m1"
    fake_run = cast(
        "state.Run", SimpleNamespace(files=runfiles.RunFiles(tmp_path / "runs", "r1"))
    )
    with pytest.raises(review_doc.ReviewError, match="rule tbhb-private-canary"):
        review_post.checked(
            review_post.Submission("github.com/o/r", 7, draft, head, stamp, clone, "GO")
        )

    clean = draft.replace(flagged, "safe prose")
    draft_path.write_text(clean)
    assert review.main(["check", "7", "--no-lint"], "tbhbdev review") == 0
    assert capsys.readouterr() == ("", "")
    assert stop("codex", payload) == ""

    posted: list[tuple[str, str, dict[str, object] | None]] = []
    monkeypatch.setattr(httpx2, "request", _github_poster(head, posted))
    sub = review_post.Submission("github.com/o/r", 7, clean, head, stamp, clone, "GO")
    parts = review_post.checked(sub)
    assert review_post.create(sub, parts, "minted", fake_run) == 99
    assert posted[-1][0] == "POST"
    assert posted[-1][2] is not None
    assert posted[-1][2]["event"] == "APPROVE"
    assert stamp in scanned[-1]


@pytest.mark.parametrize("text", ["---\npr: [\n---\n", "No frontmatter.\n"])
def test_review_stop_ignores_an_unparseable_draft(
    stop: Callable[[str, Mapping[str, object]], str], tmp_path: Path, text: str
) -> None:
    state_dir = tmp_path / "clone" / ".git" / "tbhbdev-state"
    state_dir.mkdir(parents=True)
    (state_dir / "review-7.md").write_text(text)
    payload = {**CODEX, "last_assistant_message": f"Done\nVERDICT: GO {'a' * 40}\n"}
    assert "contradicts" not in stop("codex", payload)


CONTRADICTING_DOCUMENT = (
    f"---\nschema: 2\nrepo: o/r\npr: 7\nhead_sha: '{'a' * 40}'\n"
    "tier: 2\nverdict: GO\nrun:\n  name: r1\n  provider: openai\n"
    "  model: gpt-6.2-sol\n  variant: a\n  host: reviewer.example.org\n"
    "---\n\n## Summary\n\nThe tests cover the changed path.\n\n"
    "## Verification\n\n- Read the diff.\n"
)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        (
            "review-7.md",
            f"---\npr: 7\ncommit_id: '{'a' * 40}'\nevent: APPROVE\n---\n",
        ),
        (
            "review-7.doc.md",
            CONTRADICTING_DOCUMENT,
        ),
    ],
)
def test_review_stop_sends_back_a_draft_that_contradicts_the_verdict(
    stop: Callable[[str, Mapping[str, object]], str],
    tmp_path: Path,
    name: str,
    text: str,
) -> None:
    head = "a" * 40
    state_dir = tmp_path / "clone" / ".git" / "tbhbdev-state"
    state_dir.mkdir(parents=True)
    (state_dir / name).write_text(text)
    payload = {**CODEX, "last_assistant_message": f"Done\nVERDICT: BLOCK {head}\n"}
    reason = json.loads(stop("codex", payload))["reason"]
    assert "event is APPROVE, but VERDICT: BLOCK needs REQUEST_CHANGES" in reason
