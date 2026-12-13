"""Host orchestration with fake credentials and disposable launch processes."""

import dataclasses
import hashlib
import json
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock
lazy import subprocess
lazy from collections.abc import Callable

import pytest
from run_host_fixtures import (
    HOST_FIXTURES,
    PUSH_RUN,
    Child,
    bazel_run,
    make_base,
    preparation,
)

from tbhbdev.agent import credentials, process_group, push, rescue, runfiles
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.agent.run_host import auth as host_auth
from tbhbdev.agent.run_host import bazel_shutdown as host_bazel_shutdown
from tbhbdev.agent.run_host import completion as host_completion
from tbhbdev.agent.run_host import execution as host_execution
from tbhbdev.agent.run_host import harness as host_harness
from tbhbdev.agent.run_host import preflight as host_preflight
from tbhbdev.agent.run_host import publication as host_publication
from tbhbdev.testing.builders.agent_host_example import (
    constant,
    git,
    make_run,
    repository,
)
lazy from tbhbdev.agent.run_host import state

__all__ = ["pytestmark"]

pytestmark = HOST_FIXTURES


@pytest.mark.parametrize("code", [0, 7], ids=["finished", "failed"])
def test_finished_run_writes_host_audit_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    run = make_run(tmp_path)
    prepared = preparation(run)
    _, workspace = repository(tmp_path / "repository")

    def harness(*_args: object) -> int:
        audit = Path(prepared.paths.audit_dir)
        (audit / "nested").mkdir(parents=True)
        (audit / "nested" / "event.json").write_bytes(b"event\n")
        (audit / "empty").write_bytes(b"")
        (audit / "link").symlink_to(workspace / "tracked")
        return code

    monkeypatch.setattr(host_preflight, "preflight", constant(None))
    monkeypatch.setattr(process_group, "prepare", constant(prepared))
    monkeypatch.setattr(host_harness, "run_harness", harness)
    assert host_execution.execute(run, "example") == code
    summary = run.files.path("audit.json")
    assert summary.parent == run.files.path("exit_code").parent
    assert summary.stat().st_mode & 0o777 == 0o600
    assert json.loads(summary.read_text()) == {
        "exit_code": code,
        "files": {
            "empty": hashlib.sha256(b"").hexdigest(),
            "nested/event.json": hashlib.sha256(b"event\n").hexdigest(),
        },
    }


def test_failed_preparation_still_writes_host_audit_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path)

    def refuse(_run: state.Run) -> None:
        message = "preflight refused"
        raise Invalid(message)

    monkeypatch.setattr(host_preflight, "preflight", refuse)
    assert host_execution.execute(run, "example") == host_execution.INVALID_EXIT
    assert json.loads(run.files.path("audit.json").read_text()) == {
        "exit_code": host_execution.INVALID_EXIT,
        "files": {},
    }


def test_audit_summary_error_preserves_the_runs_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path)
    monkeypatch.setattr(host_completion, "audit_summary", Mock(side_effect=OSError))
    assert host_completion.finish(run, None, None, 7) == 7
    assert run.files.path("exit_code").read_text() == "7\n"
    assert run.files.path("log").read_text() == "audit summary write failed\n"


def index_should_fail(failure: str, entry: dict[str, object]) -> bool:
    return (failure == "initial-index" and entry["exit_code"] is None) or (
        failure == "final-index" and entry["exit_code"] is not None
    )


@pytest.mark.parametrize("failure", ["initial-index", "final-index", "agent", "phase"])
def test_cleanup_failures_cannot_skip_rc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    run = make_run(tmp_path)
    prepared = dataclasses.replace(
        preparation(run),
        delivery=credentials.Delivery({}, "key", claude_profile=None),
    )
    monkeypatch.setattr(process_group, "prepare", constant(prepared))
    monkeypatch.setattr(host_harness, "run_harness", constant(7))
    monkeypatch.setattr(credentials, "signing_agent", constant(Child()))
    stopped: list[str] = []

    def stop(_child: object) -> None:
        stopped.append("stopped")
        if failure == "agent":
            raise OSError

    append = runfiles.append

    def index(root: Path, entry: dict[str, object]) -> None:
        if index_should_fail(failure, entry):
            if entry["exit_code"] is not None:
                assert run.files.path("exit_code").read_text() == "7\n"
            raise OSError
        append(root, entry)

    write = run.files.write

    def record(suffix: str, text: str) -> None:
        if failure == "phase" and text == "ended":
            raise OSError
        write(suffix, text)

    monkeypatch.setattr(host_auth, "stop_agent", stop)
    monkeypatch.setattr(runfiles, "append", index)
    monkeypatch.setattr(run.files, "write", record)
    assert host_execution.execute(run, "example") == (
        host_execution.OS_ERROR_EXIT if failure == "initial-index" else 7
    )
    check_cleanup_result(run, stopped, failure)


def check_cleanup_result(run: state.Run, stopped: list[str], failure: str) -> None:
    assert run.files.path("exit_code").read_text() == (
        f"{host_execution.OS_ERROR_EXIT}\n" if failure == "initial-index" else "7\n"
    )
    assert stopped == ([] if failure == "initial-index" else ["stopped"])
    if failure == "final-index":
        assert (
            run.files.path("log")
            .read_text()
            .endswith("completion index append failed\n")
        )


def test_signer_stop_denial_keeps_harness_rc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path)
    child = Child()
    monkeypatch.setattr(process_group, "stop_started", constant(value=False))
    agent = cast("subprocess.Popen[str]", child)
    assert host_auth.stop_agent(agent) is False
    assert child.waits == []
    assert host_completion.finish(run, None, agent, 7) == 7
    assert run.files.uncertain is True
    assert run.files.path("phase").read_text() == "unknown"
    assert run.files.path("exit_code").read_text() == "7\n"


def test_finish_survives_a_locked_base_and_a_failing_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run, prepared = bazel_run(tmp_path)
    base = make_base(prepared)
    (base / "dead").mkdir()
    (base / "dead").chmod(0)
    entries: list[dict[str, object]] = []

    def record(_root: Path, entry: dict[str, object]) -> None:
        entries.append(entry)

    monkeypatch.setattr(runfiles, "append", record)
    assert host_completion.finish(run, prepared, None, 0) == 0
    assert not base.exists()
    assert run.files.path("exit_code").read_text() == "0\n"
    assert entries[0]["bazel_shutdown"] == "exit_code=0"
    assert entries[0]["bazel_cleanup"]["bases"] == 1  # type: ignore[index]


@pytest.mark.parametrize("rc", [0, 3, 7])
def test_finish_records_rc_phase_and_index_when_cleanup_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rc: int
) -> None:
    run = make_run(tmp_path)
    monkeypatch.setattr(
        host_bazel_shutdown, "shutdown_bazel", Mock(side_effect=TypeError)
    )
    if rc == 3:
        monkeypatch.setattr(rescue, "on_fault", Mock(side_effect=RuntimeError))
    assert host_completion.finish(run, None, None, rc) == rc
    assert run.files.path("phase").read_text().strip() == "ended"
    entry = runfiles.latest(run.files.root)["example"]
    assert (entry["bazel_shutdown"], entry["bazel_cleanup"]) == ("skipped", {})
    assert entry["exit_code"] == rc
    assert run.files.path("audit.json").exists()
    assert ("fault publication failed" in run.files.path("log").read_text()) == (
        rc == 3
    )


@pytest.mark.parametrize("result", [None, "published"])
def test_finish_opens_a_draft_for_the_rescue_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, result: str | None
) -> None:
    run = make_run(tmp_path)
    prepared = preparation(run)
    workspace = Path(prepared.paths.worktree)
    on_fault = Mock(return_value=result)
    open_draft = Mock()
    monkeypatch.setattr(rescue, "on_fault", on_fault)
    monkeypatch.setattr(host_completion.draft_pr, "open_draft", open_draft)

    assert host_completion.finish(run, prepared, None, 7) == 7

    on_fault.assert_called_once_with(run, workspace, 7)
    if result is None:
        open_draft.assert_not_called()
    else:
        open_draft.assert_called_once_with(run, workspace, result)


@pytest.mark.parametrize(
    ("job_kind", "opens"),
    [("mech-fix", False), ("build-issue", True)],
)
def test_finish_skips_draft_pr_only_for_mech_fix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    job_kind: str,
    opens: bool,
) -> None:
    run = make_run(tmp_path, job_kind=job_kind)
    prepared = preparation(run)
    workspace = Path(prepared.paths.worktree)
    on_fault = Mock(return_value="published")
    open_draft = Mock()
    monkeypatch.setattr(rescue, "on_fault", on_fault)
    monkeypatch.setattr(host_completion.draft_pr, "open_draft", open_draft)

    assert host_completion.finish(run, prepared, None, 7) == 7

    on_fault.assert_called_once_with(run, workspace, 7)
    if opens:
        open_draft.assert_called_once_with(run, workspace, "published")
    else:
        open_draft.assert_not_called()


def test_rescue_saves_with_the_subject_the_draft_looks_for() -> None:
    assert rescue.SAVE == host_completion.draft_pr.SAVE


NOT_REPORTED = "not reported"
CODEX_LOG = "answer\ntokens used\n54,534\nbazel shutdown: 'x' (exit_code=0)\n"


def end_row(run: state.Run) -> dict[str, object]:
    return runfiles.latest(run.files.root)[run.files.name]


def test_finished_run_index_row_has_usage_phases_and_published(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    prepared = preparation(run)
    run.files.write("log", CODEX_LOG)
    run.files.write("branch", "agent/example")
    run.files.write("pr", "example-org/example-repo#12")
    run.setup_steps.update(
        cli_bundle=0.5, worktree=0.6, hooks=0.3, caches=0.3, harness_start=0.2
    )
    run.setup_seconds, run.model_seconds, run.publication_seconds = 1.5, 20.0, 0.25
    assert host_completion.finish(run, prepared, None, 0) == 0
    row = end_row(run)
    assert row["profile"] == run.request.profile.value
    assert row["effort"] == run.request.effort
    assert row["end_reason"] == "ok"
    assert row["usage"] == {
        "input_tokens": NOT_REPORTED,
        "output_tokens": NOT_REPORTED,
        "total_tokens": 54534,
        "cost_usd": NOT_REPORTED,
        "source": "codex log",
    }
    assert row["phase_seconds"] == {
        "setup": 2.0,
        "cli_bundle": 0.5,
        "worktree": 0.6,
        "hooks": 0.3,
        "caches": 0.3,
        "harness_start": 0.2,
        "model": 20.0,
        "publication": 0.25,
    }
    assert row["published"] == {
        "branch": "agent/example",
        "pr": 12,
        "publication": None,
    }


def test_end_record_sums_the_bazel_counts_of_every_invocation(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    run.files.write(
        "bazel-counts",
        json.dumps(
            {
                "remote_hits": 2,
                "disk_hits": 1,
                "executed": 3,
                "cacheable": 6,
                "started_ns": 20,
                "wall_seconds": 0.5,
                "server_start_seconds": 0.0,
            }
        )
        + "\n"
        + json.dumps(
            {
                "remote_hits": 4,
                "disk_hits": 0,
                "executed": 1,
                "cacheable": 5,
                "started_ns": 10,
                "wall_seconds": 4.0,
                "server_start_seconds": 1.25,
                "analysis_seconds": 0.25,
            }
        )
        + "\n",
    )
    assert host_completion.finish(run, None, None, 0) == 0
    assert end_row(run)["bazel"] == {
        "remote_hits": 6,
        "disk_hits": 1,
        "executed": 4,
        "cacheable": 11,
    }
    assert end_row(run)["first_bazel"] == {
        "wall_seconds": 4.0,
        "server_start_seconds": 1.25,
        "analysis_seconds": 0.25,
    }


def test_end_record_of_a_run_without_bazel_counts_has_zeros(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    assert host_completion.finish(run, None, None, 0) == 0
    assert end_row(run)["bazel"] == {
        "remote_hits": 0,
        "disk_hits": 0,
        "executed": 0,
        "cacheable": 0,
    }


def test_finish_rescues_before_it_writes_the_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path)
    prepared = preparation(run)
    seen: list[bool] = []

    def on_fault(*_args: object) -> None:
        seen.append(
            run.files.path("phase").exists() or run.files.exit_code_path().exists()
        )

    monkeypatch.setattr(rescue, "on_fault", on_fault)
    assert host_completion.finish(run, prepared, None, 7) == 7
    assert seen == [False]
    assert run.files.exit_code_path().exists()


@pytest.mark.parametrize(
    ("lookup", "recorded"),
    [(None, "unknown"), ("", "none"), ("42", "42")],
    ids=["failed", "empty", "found"],
)
def test_end_record_reports_the_pr_after_a_failed_lookup_and_harness_11(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    lookup: str | None,
    recorded: str,
) -> None:
    run = make_run(tmp_path)
    run.exit_producer = "harness"
    run.files.write("branch", "agent/example")
    monkeypatch.setattr(host_publication, "read_pull_number", constant(lookup))
    assert host_completion.finish(run, None, None, 11) == 11
    assert run.files.path("pr").read_text() == recorded
    assert run.files.path("exit_producer").read_text() == "harness"
    published = end_row(run)["published"]
    assert isinstance(published, dict)
    # Only a number is an opened pull request; the run file keeps the words.
    assert published["pr"] == (int(recorded) if recorded.isdigit() else None)
    assert end_row(run)["exit_producer"] == "harness"


def build_workspace(
    run: state.Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point the run at a real checkout and skip the setup that needs a host."""
    _, workspace = repository(tmp_path / "repository")
    git(workspace, "switch", "-c", f"agent/{run.files.name}")
    prepared = preparation(run)
    paths = dataclasses.replace(prepared.paths, worktree=str(workspace))
    prepared = dataclasses.replace(prepared, paths=paths)
    monkeypatch.setattr(host_preflight, "preflight", constant(None))
    monkeypatch.setattr(process_group, "prepare", constant(prepared))
    monkeypatch.setattr(push, "run", PUSH_RUN)


@pytest.mark.parametrize("raises", [False, True], ids=["returned", "raised"])
def test_the_wait_timeout_124_is_produced_by_the_wrapper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raises: bool
) -> None:
    run = make_run(tmp_path, expect_commit=True)
    build_workspace(run, tmp_path, monkeypatch)
    harness = Mock(side_effect=TimeoutError) if raises else constant(124)
    monkeypatch.setattr(host_harness, "run_harness", harness)
    assert host_execution.execute(run, "example") == 124
    assert run.files.path("exit_producer").read_text() == "wrapper"
    assert end_row(run)["exit_producer"] == "wrapper"


def test_the_commit_check_exit_4_is_produced_by_the_wrapper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path, expect_commit=True)
    build_workspace(run, tmp_path, monkeypatch)
    monkeypatch.setattr(host_harness, "run_harness", constant(0))

    def commit_check(
        run: state.Run,
        prepared: state.Prepared,
        stack: ExitStack,
        harness: Callable[[state.Run, state.Prepared, ExitStack], int],
    ) -> int:
        harness(run, prepared, stack)
        return 4

    monkeypatch.setattr(push, "run", commit_check)
    assert host_execution.execute(run, "example") == 4
    assert run.files.path("exit_producer").read_text() == "wrapper"
    assert end_row(run)["exit_producer"] == "wrapper"


def test_republish_that_returns_zero_records_the_pull_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path, expect_commit=True)
    run.request = dataclasses.replace(run.request, start_ref="refs/heads/topic")
    build_workspace(run, tmp_path, monkeypatch)

    def harness(*_args: object) -> int:
        run.files.write("head", "a" * 40)
        return 0

    def republish(*_args: object) -> int:
        run.files.write("branch", "topic")
        return 0

    monkeypatch.setattr(host_harness, "run_harness", harness)
    monkeypatch.setattr(host_publication, "origin_contains", Mock(return_value=False))
    monkeypatch.setattr(host_publication.republish, "republish", republish)
    monkeypatch.setattr(host_publication, "read_pull_number", constant("42"))
    assert host_execution.execute(run, "example") == 0
    assert run.files.path("pr").read_text() == "42"
    published = cast("dict[str, object]", end_row(run)["published"])
    assert published["pr"] == 42


def test_run_without_branch_or_pr_files_published_nothing(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    run.files.write("pr", "garbage")
    assert host_completion.finish(run, None, None, 0) == 0
    assert end_row(run)["published"] == {
        "branch": None,
        "pr": None,
        "publication": None,
    }


def test_run_that_raised_before_launch_has_no_model_or_publication_phase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path)

    def refuse(_run: state.Run) -> None:
        message = "preflight refused"
        raise Invalid(message)

    monkeypatch.setattr(host_preflight, "preflight", refuse)
    assert host_execution.execute(run, "example") == host_execution.INVALID_EXIT
    row = end_row(run)
    phases = cast("dict[str, float | None]", row["phase_seconds"])
    assert phases["model"] is None
    assert phases["publication"] is None
    assert set(row["usage"].values()) == {NOT_REPORTED}  # type: ignore[union-attr]


def test_unreadable_log_keeps_the_rc_and_the_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path)
    run.files.write("log", CODEX_LOG)
    real_open = Path.open

    def opening(path: Path, *args: object, **kwargs: object) -> object:
        if path == run.files.path("log") and args[:1] == ("rb",):
            raise PermissionError
        return real_open(path, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(Path, "open", opening)
    assert host_completion.finish(run, None, None, 7) == 7
    assert run.files.path("exit_code").read_text() == "7\n"
    row = end_row(run)
    assert row["exit_code"] == 7
    assert row["usage"]["total_tokens"] == NOT_REPORTED  # type: ignore[index]
    assert "error_tail" not in row


def test_publication_seconds_run_from_the_end_of_the_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path)
    run.waited = 10.0
    monkeypatch.setattr(host_execution, "time", SimpleNamespace(monotonic=lambda: 14.5))
    monkeypatch.setattr(push, "run", constant(0))
    monkeypatch.setattr(host_publication, "require_commit", constant(0))
    assert host_execution.run_and_check(run, preparation(run), ExitStack()) == 0
    assert run.publication_seconds == 4.5


def test_a_read_run_ends_with_exit_code_0_and_posts_no_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path)
    run.request = dataclasses.replace(
        run.request, profile=Profile.READ, expect_commit=False
    )
    monkeypatch.setattr(push, "run", constant(0))
    monkeypatch.setattr(
        host_publication, "post_review", Mock(side_effect=AssertionError)
    )
    assert host_execution.run_and_check(run, preparation(run), ExitStack()) == 0


def test_claude_limit_line_records_ended_for_in_index(tmp_path: Path) -> None:
    run = make_run(
        tmp_path, harness="claude", claude_profile="primary", reason="example"
    )
    run.files.write("out", "You've hit your weekly limit \xb7 resets 3am (UTC)\n")
    assert host_completion.finish(run, None, None, 1) == 1
    row = end_row(run)
    assert row["ended_for"] == {"limit": "weekly", "resets": "3am (UTC)"}
    assert row["end_reason"] == "limit: weekly"


def test_claude_normal_result_omits_ended_for_in_index(tmp_path: Path) -> None:
    run = make_run(
        tmp_path, harness="claude", claude_profile="primary", reason="example"
    )
    result = {
        "type": "result",
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }
    run.files.write("out", json.dumps(result) + "\n")
    assert host_completion.finish(run, None, None, 0) == 0
    row = end_row(run)
    assert "ended_for" not in row
    assert row["usage"]["source"] == "claude result"  # type: ignore[index]


def test_failed_run_records_last_20_non_bazel_log_lines(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    harness_lines = [f"harness line {i}" for i in range(1, 31)]
    log_lines = [
        *harness_lines[:25],
        "",
        "   ",
        *harness_lines[25:],
        "bazel shutdown: '/example/base' (exit_code=0)",
        "bazel cleanup: freed {'bytes': 1, 'inodes': 1, 'bases': 1}",
    ]
    run.files.write("log", "\n".join(log_lines) + "\n")
    assert host_completion.finish(run, None, None, 101) == 101
    assert end_row(run)["error_tail"] == harness_lines[-20:]


@pytest.mark.parametrize("rc", [0, 124, 143])
def test_normal_or_signal_exit_omits_error_tail(tmp_path: Path, rc: int) -> None:
    run = make_run(tmp_path)
    run.files.write("log", "harness line 1\nharness line 2\n")
    assert host_completion.finish(run, None, None, rc) == rc
    assert "error_tail" not in end_row(run)


QUOTA_LOG = (
    "error: Individual quota reached, Resets in 15m\n"
    'AGY_ERROR RESOURCE_EXHAUSTED (code 429) {"retryable":true}\n'
    "harness exited 3\n"
    "fault publication: nothing to publish\n"
)


def test_quota_error_at_the_end_of_the_log_ends_the_run_for_quota(
    tmp_path: Path,
) -> None:
    run = make_run(tmp_path, harness="agy", model="gemini-example", timeout=900)
    run.files.write("log", QUOTA_LOG)
    assert host_completion.finish(run, None, None, 3) == 3
    row = end_row(run)
    assert row["exit_code"] == 3
    assert row["end_reason"] == "quota"
    assert row["ended_for"] == {"limit": "individual", "resets": "in 15m"}


@pytest.mark.parametrize(
    ("code", "harness_log", "reason"),
    [
        (0, "", "no new commit: the build required one (--expect-commit)"),
        (6, "AGY_ERROR RESOURCE_EXHAUSTED (code 429)\n", "quota"),
    ],
    ids=["missing-commit", "harness-exit-6"],
)
def test_build_end_reason_survives_rescue(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    code: int,
    harness_log: str,
    reason: str,
) -> None:
    run = make_run(tmp_path, expect_commit=True)
    _, workspace = repository(tmp_path / "repository")
    git(workspace, "switch", "-c", f"agent/{run.files.name}")
    prepared = preparation(run)
    prepared = dataclasses.replace(
        prepared, paths=dataclasses.replace(prepared.paths, worktree=str(workspace))
    )

    def harness(*_args: object) -> int:
        run.files.write("launched", "\n")
        run.files.write("log", harness_log)
        return code

    monkeypatch.setattr(host_preflight, "preflight", constant(None))
    monkeypatch.setattr(process_group, "prepare", constant(prepared))
    monkeypatch.setattr(host_harness, "run_harness", harness)
    monkeypatch.setattr(push, "run", PUSH_RUN)

    assert host_execution.execute(run, "example") == 6
    assert "fault publication: nothing to publish" in run.files.path("log").read_text()
    row = end_row(run)
    assert row["exit_code"] == 6
    assert row["end_reason"] == reason


def test_other_harness_failure_records_last_log_line_as_end_reason(
    tmp_path: Path,
) -> None:
    run = make_run(tmp_path)
    run.files.write("log", "harness line 1\nharness exited 3\n")
    assert host_completion.finish(run, None, None, 3) == 3
    assert end_row(run)["end_reason"] == "harness exited 3"


@pytest.mark.parametrize(
    ("rc", "expected"),
    [(124, "timeout"), (143, "terminated"), (7, "exit 7")],
)
def test_ended_run_without_log_tail_records_end_reason(
    tmp_path: Path, rc: int, expected: str
) -> None:
    run = make_run(tmp_path)
    assert host_completion.finish(run, None, None, rc) == rc
    assert end_row(run)["end_reason"] == expected


def test_error_tail_truncates_long_lines_to_300_chars(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    run.files.write("log", "x" * 500 + "\n")
    assert host_completion.finish(run, None, None, 101) == 101
    assert end_row(run)["error_tail"] == ["x" * 300]


def test_finished_run_without_provider_usage_marks_account_usage_unmeasured(
    tmp_path: Path,
) -> None:
    run = make_run(tmp_path)
    assert host_completion.finish(run, None, None, 0) == 0
    account_usage = cast("dict[str, object]", end_row(run)["account_usage"])
    assert account_usage["run_id"] == run.files.name
    assert account_usage["account"] == run.request.account
    assert account_usage["status"] == "unmeasured"
    assert account_usage["measured"] is False
    assert (account_usage["measured_units"], account_usage["slices"]) == (None, [])


def test_finished_run_exports_reconciled_provider_slices_and_ignores_modeled(
    tmp_path: Path,
) -> None:
    run = make_run(tmp_path)
    payload = {
        "bins": [
            {
                "source": "modeled",
                "started_at": 0.0,
                "ended_at": 40.0,
                "charged_units": 500.0,
                "measured": True,
                "windows": [
                    {"reset_start": 0.0, "reset_end": 40.0, "allowance": 500.0}
                ],
            },
            {
                "source": "provider",
                "started_at": 10.0,
                "ended_at": 35.0,
                "charged_units": 25.0,
                "windows": [
                    {"reset_start": 0.0, "reset_end": 20.0, "allowance": 50.0},
                    {"reset_start": 20.0, "reset_end": 40.0, "allowance": 100.0},
                ],
            },
        ]
    }
    run.files.write("provider-usage.json", json.dumps(payload))
    assert host_completion.finish(run, None, None, 0) == 0
    account_usage = cast("dict[str, object]", end_row(run)["account_usage"])
    assert (account_usage["status"], account_usage["measured"]) == ("measured", True)
    assert account_usage["measured_units"] == 25.0
    assert account_usage["allowance_share"] == pytest.approx(0.35)
    slices = cast("list[dict[str, object]]", account_usage["slices"])
    assert [(s["charged_units"], s["allowance"]) for s in slices] == [
        (10.0, 50.0),
        (15.0, 100.0),
    ]
