"""Exercise run completion through the installed hook command."""

import io
import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import run_stop_hook, runfiles
from tbhbdev.agent.run_stop_hook import main
from tbhbdev.testing.builders.agent_host_example import (
    commit,
    git,
    repository,
    run_request,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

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
    for _ in range(run_stop_hook.MAX_BLOCKS):
        reason = json.loads(stop("claude", CLAUDE))["reason"]
        assert "558" in reason
        assert "limit 400" in reason
    assert calls[0] == (run["start"], run["reference"])
    assert stop("claude", CLAUDE) == ""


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
