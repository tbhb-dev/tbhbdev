"""Host orchestration with fake credentials and disposable launch processes."""

import dataclasses
import hashlib
import json
import os
import shlex
import signal
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import Mock
lazy import subprocess
lazy from collections.abc import Callable

import pytest

from tbhbdev.agent import (
    credentials,
    lifecycle,
    process_group,
    push,
    rescue,
    runfiles,
)
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.agent.run_host import auth as host_auth
from tbhbdev.agent.run_host import bazel_shutdown as host_bazel_shutdown
from tbhbdev.agent.run_host import completion as host_completion
from tbhbdev.agent.run_host import dispatcher as host_dispatcher
from tbhbdev.agent.run_host import execution as host_execution
from tbhbdev.agent.run_host import harness as host_harness
from tbhbdev.agent.run_host import preflight as host_preflight
from tbhbdev.agent.run_host import publication as host_publication
from tbhbdev.testing.builders.agent_host_example import (
    constant,
    git,
    make_run,
    preparation,
    repository,
)
from tbhbdev.testing.fakes.host_runtime import Child
lazy from tbhbdev.agent.run_host import state

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    type _BazelRun = Callable[..., tuple[state.Run, state.Prepared]]

__all__ = ["pytestmark"]

PUSH_RUN = push.run
pytestmark = pytest.mark.usefixtures("host_run")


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
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bazel_run: _BazelRun
) -> None:
    run, prepared = bazel_run(tmp_path, create_base=True)
    base = prepared.bases[0]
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


@pytest.mark.parametrize("job_kind", ["mech-fix", "build-issue"])
def test_finish_rescues_without_opening_a_draft_pr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, job_kind: str
) -> None:
    run = make_run(tmp_path, job_kind=job_kind)
    prepared = preparation(run)
    workspace = Path(prepared.paths.worktree)

    def publish(target: state.Run, *_args: object) -> None:
        target.files.write("branch", "agent/example")
        target.files.write("head", "a" * 40)

    on_fault = Mock(side_effect=publish)
    record_pr = Mock(return_value="")
    monkeypatch.setattr(rescue, "on_fault", on_fault)
    monkeypatch.setattr(host_publication, "record_pull_request", record_pr)

    assert host_completion.finish(run, prepared, None, 124) == 124

    on_fault.assert_called_once_with(run, workspace, 124, None)
    record_pr.assert_called_once_with(run, "agent/example")
    assert not hasattr(host_completion, "draft_pr")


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
    (account_slice,) = row["usage_slices"]  # type: ignore[misc]
    assert account_slice["account"] == run.request.account
    assert account_slice["run_id"] == run.files.name
    assert account_slice["basis"] == "unmeasured"
    assert account_slice["units"] is None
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
    want = {"remote_hits": 6, "disk_hits": 1, "executed": 4, "cacheable": 11}
    assert end_row(run)["bazel"] == want
    first = {
        "wall_seconds": 4.0,
        "server_start_seconds": 1.25,
        "analysis_seconds": 0.25,
    }
    assert end_row(run)["first_bazel"] == first


def test_end_record_of_a_run_without_bazel_counts_has_zeros(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    assert host_completion.finish(run, None, None, 0) == 0
    zeros = dict.fromkeys(("remote_hits", "disk_hits", "executed", "cacheable"), 0)
    assert end_row(run)["bazel"] == zeros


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
    run: state.Run,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    """Point the run at a real checkout and skip the setup that needs a host."""
    _, workspace = repository(tmp_path / "repository")
    git(workspace, "switch", "-c", f"agent/{run.files.name}")
    prepared = preparation(run)
    paths = dataclasses.replace(prepared.paths, worktree=str(workspace))
    prepared = dataclasses.replace(prepared, paths=paths)
    monkeypatch.setattr(host_preflight, "preflight", constant(None))
    monkeypatch.setattr(process_group, "prepare", constant(prepared))
    mocker.patch.object(push, "run", autospec=False, new=PUSH_RUN)


@pytest.mark.parametrize("raises", [False, True], ids=["returned", "raised"])
def test_the_wait_timeout_124_is_produced_by_the_wrapper(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    raises: bool,
) -> None:
    run = make_run(tmp_path, expect_commit=True)
    build_workspace(run, tmp_path, monkeypatch, mocker)
    harness = Mock(side_effect=TimeoutError) if raises else constant(124)
    monkeypatch.setattr(host_harness, "run_harness", harness)
    assert host_execution.execute(run, "example") == 124
    assert run.files.path("exit_producer").read_text() == "wrapper"
    assert end_row(run)["exit_producer"] == "wrapper"


@pytest.mark.parametrize(
    ("outcome", "rc"),
    [("returns", 0), ("fails", 3), ("times out", 124)],
)
def test_a_spike_report_is_moved_whatever_the_harness_did(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    outcome: str,
    rc: int,
) -> None:
    run = make_run(tmp_path, role="spike", expect_commit=False)
    build_workspace(run, tmp_path, monkeypatch, mocker)
    workspace = tmp_path / "repository" / "clone"

    def harness(*_args: object, **_kwargs: object) -> int:
        folder = workspace / "spike-report"
        folder.mkdir(exist_ok=True)
        (folder / "README.md").write_text("result\n")
        if outcome == "times out":
            raise TimeoutError
        return rc

    monkeypatch.setattr(host_harness, "run_harness", harness)
    assert host_execution.execute(run, "example") == rc
    assert (run.files.path("report") / "README.md").read_text() == "result\n"
    assert not (workspace / "spike-report").exists()


def test_the_commit_check_exit_4_is_produced_by_the_wrapper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    run = make_run(tmp_path, expect_commit=True)
    build_workspace(run, tmp_path, monkeypatch, mocker)
    monkeypatch.setattr(host_harness, "run_harness", constant(0))

    def commit_check(
        run: state.Run,
        prepared: state.Prepared,
        stack: ExitStack,
        harness: Callable[[state.Run, state.Prepared, ExitStack], int],
    ) -> int:
        harness(run, prepared, stack)
        return 4

    mocker.patch.object(push, "run", autospec=True, side_effect=commit_check)
    assert host_execution.execute(run, "example") == 4
    assert run.files.path("exit_producer").read_text() == "wrapper"
    assert end_row(run)["exit_producer"] == "wrapper"


def test_republish_that_returns_zero_records_the_pull_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    run = make_run(tmp_path, expect_commit=True)
    run.request = dataclasses.replace(run.request, start_ref="refs/heads/topic")
    build_workspace(run, tmp_path, monkeypatch, mocker)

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
    assert end_row(run)["published"] == dict.fromkeys(("branch", "pr", "publication"))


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
    assert (phases["model"], phases["publication"]) == (None, None)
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
    assert (row["exit_code"], row["usage"]["total_tokens"]) == (7, NOT_REPORTED)  # type: ignore[index]
    assert "error_tail" not in row


def test_publication_seconds_run_from_the_end_of_the_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    run = make_run(tmp_path)
    run.waited = 10.0
    monkeypatch.setattr(host_execution, "time", SimpleNamespace(monotonic=lambda: 14.5))
    mocker.patch.object(push, "run", autospec=True, return_value=0)
    monkeypatch.setattr(host_publication, "require_commit", constant(0))
    assert host_execution.run_and_check(run, preparation(run), ExitStack()) == 0
    assert run.publication_seconds == 4.5


def test_a_read_run_ends_with_exit_code_0_and_posts_no_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    run = make_run(tmp_path)
    run.request = dataclasses.replace(
        run.request, profile=Profile.READ, expect_commit=False
    )
    mocker.patch.object(push, "run", autospec=True, return_value=0)
    monkeypatch.setattr(
        host_publication, "post_review", Mock(side_effect=AssertionError)
    )
    assert host_execution.run_and_check(run, preparation(run), ExitStack()) == 0


def test_claude_limit_line_records_ended_for_in_index(tmp_path: Path) -> None:
    run = make_run(tmp_path, **_SP)
    run.files.write("out", "You've hit your weekly limit \xb7 resets 3am (UTC)\n")
    assert host_completion.finish(run, None, None, 1) == 1
    row = end_row(run)
    assert (row["ended_for"], row["end_reason"]) == (
        {"limit": "weekly", "resets": "3am (UTC)"},
        "limit: weekly",
    )


def test_claude_normal_result_omits_ended_for_in_index(tmp_path: Path) -> None:
    run = make_run(tmp_path, **_SP)
    result = {"type": "result", "usage": {"input_tokens": 10, "output_tokens": 5}}
    run.files.write("out", json.dumps(result) + "\n")
    assert host_completion.finish(run, None, None, 0) == 0
    row = end_row(run)
    assert "ended_for" not in row
    assert row["usage"]["source"] == "claude result"  # type: ignore[index]


def test_failed_run_records_last_20_non_bazel_log_lines(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    harness_lines = [f"harness line {i}" for i in range(1, 31)]
    log_lines = [*harness_lines[:25], "", "   ", *harness_lines[25:]]
    log_lines += [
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
    assert (row["exit_code"], row["end_reason"], row["ended_for"]) == (
        3,
        "quota",
        {"limit": "individual", "resets": "in 15m"},
    )


@pytest.mark.parametrize(
    "case",
    [
        (0, "", "no new commit: the build required one (--expect-commit)"),
        (6, "AGY_ERROR RESOURCE_EXHAUSTED (code 429)\n", "quota"),
    ],
    ids=["missing-commit", "harness-exit-6"],
)
def test_build_end_reason_survives_rescue(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    case: tuple[int, str, str],
) -> None:
    code, harness_log, reason = case
    run = make_run(tmp_path, expect_commit=True)
    _, workspace = repository(tmp_path / "repository")
    git(workspace, "switch", "-c", f"agent/{run.files.name}")
    prepared = preparation(run)
    paths = dataclasses.replace(prepared.paths, worktree=str(workspace))
    prepared = dataclasses.replace(prepared, paths=paths)

    def harness(*_args: object) -> int:
        run.files.write("launched", "\n")
        run.files.write("log", harness_log)
        return code

    monkeypatch.setattr(host_preflight, "preflight", constant(None))
    monkeypatch.setattr(process_group, "prepare", constant(prepared))
    monkeypatch.setattr(host_harness, "run_harness", harness)
    mocker.patch.object(push, "run", autospec=PUSH_RUN, side_effect=PUSH_RUN)

    assert host_execution.execute(run, "example") == 6
    assert "fault publication: nothing to publish" in run.files.path("log").read_text()
    row = end_row(run)
    assert (row["exit_code"], row["end_reason"]) == (6, reason)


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
    (run := make_run(tmp_path)).files.write("log", "x" * 500 + "\n")
    assert host_completion.finish(run, None, None, 101) == 101
    assert end_row(run)["error_tail"] == ["x" * 300]


def test_finish_writes_terminal_receipt(tmp_path: Path) -> None:
    for rc, outcome, cause in ((0, "success", "ok"), (7, "failure", "exit 7")):
        (root := tmp_path / str(rc)).mkdir()
        run = make_run(root)
        assert host_completion.finish(run, None, None, rc) == rc
        receipt = json.loads(run.files.path("terminal.json").read_text())
        assert isinstance(receipt.pop("ended_at"), str)
        assert receipt == {"outcome": outcome, "cause": cause, "exit_code": rc}


_P, _B = ("plan", "claude-opus-4-6"), ("build", "claude-sonnet-4-6")
_SP = {"harness": "claude", "claude_profile": "primary", "reason": "split"}


def _run_split(
    tmp_path: Path,
    mocker: MockerFixture,
    plan: tuple[int, int] = (0, 1),
    extra: tuple[str, ...] = ("", "", ""),
    timeout: int | tuple[int | None, float] | None = None,
) -> tuple[int, state.Run, list[dict[str, object]]]:
    lim, dl = timeout if isinstance(timeout, tuple) else (timeout, None)
    run = make_run(tmp_path, timeout=lim, plan_model=_P[1], model=_B[1], **_SP)
    run.deadline = run.deadline if dl is None else dl
    len(extra) > 3 and run.files.write("schema.json", extra[3])
    prep, rec = preparation(run), tmp_path / "inv.jsonl"
    if hasattr(host_harness.gh_refresh.serve, "assert_called"):
        dlv = credentials.Delivery({}, None, None, credentials.StoredToken("t", 1.0))
        prep = dataclasses.replace(prep, delivery=dlv)
    fake = runfiles.private_dir(tmp_path / "bin") / "claude"
    plan_text = "   \n" if plan[1] < 0 else "# P\n"
    script = (
        "import json,os,pathlib,signal,sys,time;a=sys.argv[1:]\n"
        'g=lambda k:a[a.index(k)+1];m=g("--permission-mode")\n'
        's=json.loads(g("--settings"))\n'
        f"open({str(rec)!r},'a').write(json.dumps({{'mode':m,'model':g('--model'),"
        "'settings':s,'stop':json.loads(os.environ['TBHBDEV_RUN_STOP']),"
        "'brief':sys.stdin.read()})+'\\n')\n"
        'if m=="plan":\n p=pathlib.Path(s["plansDirectory"]);(p/"ignored.md").mkdir();'
        '(p/"notes.txt").write_text("planning notes");'
        f'[(p/f"plan-{{i}}.md").write_text({plan_text!r}) '
        f"for i in range({abs(plan[1])})]\n"
        f"{extra[0]} sys.exit({plan[0]})\n{extra[1]}"
    )
    fake.write_text(
        f'#!/bin/sh\n[ "$1" = --version ] && {{ {extra[2]}exit 0; }}\n'
        f'exec {shlex.quote(sys.executable)} -c {shlex.quote(script)} "$@"\n'
    )
    fake.chmod(0o700)
    patch, orig = mocker.patch.object, host_preflight.host_tools.resolve

    def res(k: str, *a: object, **kw: object) -> str:
        return str(fake) if k == "claude" else orig(k, *a, **kw)  # type: ignore[arg-type]

    def _ok(_r: object, _p: object, rc: int) -> int:
        return rc

    patch(host_preflight.host_tools, "resolve", autospec=True, side_effect=res)
    patch(process_group, "prepare", autospec=True, return_value=prep)
    patch(host_execution, "_check", autospec=True, side_effect=_ok)
    with runfiles.locked(run.files.path("run.lock")):
        rc = host_execution.execute(run, "build the feature")
    rows = [json.loads(x) for x in rec.read_text().splitlines()] if rec.exists() else []
    return rc, run, rows


def test_split_handoff(tmp_path: Path, mocker: MockerFixture) -> None:
    p_obj = mocker.patch.object
    pins = p_obj(host_preflight.agent_host_tools, "install_pins", autospec=True)
    (runfiles.private_dir(tmp_path / "home" / "worktree") / "mise.toml").write_text("")
    t_s, active_run = cast("list[float | None]", []), cast("list[state.Run]", [])
    orig_write, orig_exec = runfiles.RunFiles.write, host_execution.execute

    def _wrap_write(self: runfiles.RunFiles, suffix: str, text: str) -> None:
        if suffix == "launched" and active_run:
            t_s.append(active_run[0].setup_seconds)
        orig_write(self, suffix, text)

    def _capture(run_obj: state.Run, text: str, **kw: object) -> int:
        active_run.append(run_obj)
        return orig_exec(run_obj, text, **kw)  # type: ignore[arg-type]

    p_obj(runfiles.RunFiles, "write", autospec=True, side_effect=_wrap_write)
    p_obj(host_execution, "execute", autospec=True, side_effect=_capture)
    u = '{"usage":{"input_tokens":10,"output_tokens":5},"total_cost_usd":0.5}'
    bu = '{"usage":{"input_tokens":20,"output_tokens":10},"total_cost_usd":0.25}'
    pad = f'"x"*64+" "*({host_completion.OUTPUT_LIMIT}-{len(u)})+{u!r}'
    ex = f' print({pad} if m=="plan" and "--output-format" in a else "plain")\n'
    b_ex = f'if m!="plan": print({bu!r})\n'
    extra = (ex, b_ex, "", '{"type":"object"}')
    rc, run, inv = _run_split(tmp_path, mocker, extra=extra)
    assert (rc, run.deadline, pins.call_count) == (0, float("inf"), 1)
    assert (t_s[0] is not None, t_s) == (True, [t_s[0]] * 2)
    pdir, (p, b) = run.files.path("plans"), inv
    assert (pdir / "plan-0.md").is_file()
    assert [(c["mode"], c["model"]) for c in inv] == [_P, ("bypassPermissions", _B[1])]
    assert cast("dict[str, object]", p["settings"])["plansDirectory"] == str(pdir)
    p_stop, b_stop = [cast("dict[str, str]", d["stop"]) for d in (p, b)]
    assert (p_stop["plans_dir"], "plans_dir" in b_stop) == (str(pdir), False)
    assert p_stop["counter"].endswith("plan-stop-count")
    assert b_stop["counter"].endswith("stop-count")
    plan_brief, build_brief = cast("str", p["brief"]), cast("str", b["brief"])
    assert f"Save exactly one Markdown plan in {pdir}." in plan_brief
    assert "build the feature" in plan_brief
    assert "Open the draft pull request" not in plan_brief
    plan_path = str(pdir / "plan-0.md")
    assert f"Carry out the plan in {plan_path}." in build_brief
    assert "Keep the plan path out of commits and pull request text." in build_brief
    assert "Open the draft pull request" in build_brief
    idx = cast("list[dict[str, object]]", (row := end_row(run))["runs"])
    assert (row["plan_model"], idx[0]["plan_file"]) == (_P[1], plan_path)
    want_u = {"input_tokens": 30, "output_tokens": 15, "total_tokens": 45}
    assert row["usage"] == want_u | {"cost_usd": 0.75, "source": "claude result"}
    assert (
        cast("dict[str, object]", idx[0]["usage"])["total_tokens"],
        cast("dict[str, object]", idx[1]["usage"])["total_tokens"],
    ) == (15, 30)
    assert [(r["phase"], r["model"]) for r in idx] == [_P, _B]


@pytest.mark.parametrize(
    "case",
    [
        ((0, 0), 1, "0 plan", None, False),
        ((0, 2), 1, "2 plan", None, False),
        ((0, -1), 1, "empty plan", "empty plan file", False),
        ((7, 0), 7, "exited 7", None, False),
        ((0, 1), 1, "stop unproven", "plan group stop unproven", True),
    ],
)
def test_split_plan_failure(
    tmp_path: Path,
    mocker: MockerFixture,
    case: tuple[tuple[int, int], int, str, str | None, bool],
) -> None:
    if case[4]:
        patch = mocker.patch.object
        patch(process_group, "stop_started", autospec=True, return_value=False)
    rc, run, inv = _run_split(tmp_path, mocker, plan=case[0])
    assert (rc, [c["mode"] for c in inv]) == (case[1], ["plan"])
    assert case[2] in run.files.path("log").read_text().lower()
    if case[3] is not None:
        assert end_row(run)["end_reason"] == case[3]
    if case[4]:
        assert run.files.path("phase").read_text() == "unknown"


def test_split_plan_limit_notice(tmp_path: Path, mocker: MockerFixture) -> None:
    notice = ' print("You\\x27ve hit your weekly limit · resets Apr 20")\n'
    rc, run, _ = _run_split(tmp_path, mocker, plan=(1, 0), extra=(notice, "", ""))
    row = end_row(run)
    assert (rc, row["end_reason"]) == (1, "limit: weekly")
    assert row["ended_for"] == {"limit": "weekly", "resets": "Apr 20"}
    assert "limit: weekly (resets Apr 20)" in run.files.path("log").read_text()
    idx = cast("list[dict[str, object]]", row["runs"])
    assert [(r["phase"], r["model"], r["exit_code"]) for r in idx] == [(*_P, 1)]


def _before_stop(mocker: MockerFixture, fn: Callable[[], object]) -> None:
    orig = process_group.stop_owned

    def _w(*a: object, **kw: object) -> bool:
        return (fn(), orig(*a, **kw))[1]  # type: ignore[arg-type]

    mocker.patch.object(process_group, "stop_owned", autospec=True, side_effect=_w)


@pytest.mark.parametrize("plan_stop", [True, False])
def test_split_sighup(tmp_path: Path, mocker: MockerFixture, plan_stop: bool) -> None:
    b_ex = 'if m!="plan":os.kill(os.getppid(),signal.SIGHUP);time.sleep(5)\n'
    wanted, runs_want = ["plan", "bypassPermissions"], [(*_P, 0), (*_B, 143)]
    if plan_stop:
        _before_stop(mocker, lambda: os.kill(os.getpid(), signal.SIGHUP))
        b_ex, wanted, runs_want = "", ["plan"], [(_P[0], _P[1], 143)]
    sigs = process_group.INTERRUPTS
    prev = {s: signal.signal(s, host_dispatcher.interrupt) for s in sigs}
    try:
        rc, run, inv = _run_split(tmp_path, mocker, extra=("", b_ex, ""))
    finally:
        [signal.signal(num, handler) for num, handler in prev.items()]
    assert (rc, run.files.path("exit_code").read_text()) == (143, "143\n")
    assert ([c["mode"] for c in inv], process_group.cleaning()) == (wanted, False)
    idx = cast("list[dict[str, object]]", end_row(run)["runs"])
    assert [(r["phase"], r["model"], r["exit_code"]) for r in idx] == runs_want


def _timeout_case(
    tmp_path: Path, mocker: MockerFixture, case: str
) -> tuple[tuple[str, str, str], int | tuple[int | None, float] | None, list[str]]:
    v = f'f={shlex.quote(str(tmp_path / "v"))};[ -f "$f" ]&&exec sleep 5;touch "$f";'
    lim: int | tuple[int | None, float] | None = None if case == "cred-stop" else 1
    if case == "stop":
        _before_stop(mocker, lambda: time.sleep(1.1))
        return ("", "", ""), lim, ["plan"]
    if case == "version":
        assert not host_harness.launch_version("x", deadline=-1.0)
        return (" time.sleep(0.5)\n", "", f"{v} "), lim, ["plan"]
    if case.startswith("cred"):
        gh, s = host_harness.gh_refresh, (r := tmp_path / "runs") / "example.stop"

        def _s(*_a: object, **_kw: object) -> ExitStack:
            if (r / "example.plans/plan-0.md").exists():
                s.write_text("\n") if case == "cred-stop" else time.sleep(1.1)
            return ExitStack()

        mocker.patch.object(gh, "serve", autospec=True, side_effect=_s)
        return ("", "", ""), lim, ["plan"]
    if case == "startup":
        return ("", "", ""), (None, 0.0), []
    return (
        (" time.sleep(3)\n", 'if m != "plan": time.sleep(4)\n', ""),
        6,
        ["plan", "bypassPermissions"],
    )


@pytest.mark.parametrize(
    "case", ["build", "stop", "version", "cred", "cred-stop", "startup"]
)
def test_split_timeout(tmp_path: Path, mocker: MockerFixture, case: str) -> None:
    resolve, t0 = mocker.spy(host_preflight, "resolve_harness"), time.monotonic()
    extra, lim, wanted = _timeout_case(tmp_path, mocker, case)
    rc, run, inv = _run_split(tmp_path, mocker, extra=extra, timeout=lim)
    want_rc = 143 if case == "cred-stop" else 124
    assert (rc, [c["mode"] for c in inv]) == (want_rc, wanted)
    if case == "startup":
        idx = cast("list[dict[str, object]]", end_row(run)["runs"])
        assert [(r["phase"], r["model"], r["exit_code"]) for r in idx] == [(*_P, 124)]
    assert case != "stop" or resolve.call_count == 2
    assert case != "version" or time.monotonic() - t0 < 3.0


def test_split_local_kill(tmp_path: Path, mocker: MockerFixture) -> None:
    seen, patch = threading.Event(), mocker.patch.object
    orig_k, orig_w = process_group.kill_recorded, host_harness.wait_harness

    def _track(*a: object, **kw: object) -> int:
        try:
            return orig_k(*a, **kw)  # type: ignore[arg-type]
        except process_group.StaleGroupError:
            seen.set()
            raise

    patch(process_group, "kill_recorded", autospec=True, side_effect=_track)
    futs: list[Future[int]] = []

    def _kill(r: state.Run, child: object) -> int:
        rc = orig_w(r, child)  # type: ignore[arg-type]
        assert r.files.path("phase").read_text() == "running"
        assert process_group.identity(process_group.read_record(r.files).pgid) is None
        futs.append(pool.submit(lifecycle.kill_local, r.files, 5))
        assert seen.wait(timeout=5)
        return rc

    patch(host_harness, "wait_harness", autospec=True, side_effect=_kill)
    with ThreadPoolExecutor(max_workers=1) as pool:
        rc, run, inv = _run_split(tmp_path, mocker)
    assert (futs[0].result(), rc, [c["mode"] for c in inv]) == (0, 143, ["plan"])
    assert run.files.path("exit_code").read_text() == "143\n"
