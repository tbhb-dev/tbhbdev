"""Provider rollout and transcript usage slice tests for host completion."""

import json
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, cast

from run_host_fixtures import HOST_FIXTURES, preparation

from tbhbdev.agent import runfiles
from tbhbdev.agent.run_host import completion as host_completion
from tbhbdev.testing.builders.agent_host_example import make_run

if TYPE_CHECKING:
    from tbhbdev.agent.run_host import state

__all__ = ["pytestmark"]
pytestmark = HOST_FIXTURES
_CODEX_LOG = "answer\ntokens used\n54,534\nbazel shutdown: 'x' (exit_code=0)\n"


def _end_row(run: state.Run) -> dict[str, object]:
    return runfiles.latest(run.files.root)[run.files.name]


def _codex_event(resets_at: int) -> str:
    rate = {"primary": {"window_minutes": 300, "resets_at": resets_at}}
    ev = {"type": "event_msg", "payload": {"type": "token_count", "rate_limits": rate}}
    return json.dumps(ev)


def _setup_codex(
    tmp_path: Path, offset: float, *resets: int
) -> tuple[state.Run, state.Prepared]:
    run = make_run(tmp_path)
    run.started = time.time() - offset
    prepared = preparation(run)
    run.files.write("log", _CODEX_LOG)
    sessions = Path(prepared.paths.codex_home) / "sessions"
    sessions.mkdir(parents=True)
    (sessions / "rollout-1.jsonl").write_text(
        "\n".join(_codex_event(v) for v in resets) + "\n"
    )
    return run, prepared


def test_codex_rollout_windows_measure_completed_run_slice(tmp_path: Path) -> None:
    resets_at = int(time.time()) + 3600
    run, prepared = _setup_codex(tmp_path, 10.0, resets_at)
    outside = tmp_path / "outside.jsonl"
    outside.write_text(_codex_event(resets_at + 99999) + "\n")
    kept = tmp_path / "state/tbhbdev/sessions/kept" / run.files.name / "codex"
    kept.mkdir(parents=True)
    (kept / "rollout-link.jsonl").symlink_to(outside)
    assert host_completion.finish(run, prepared, None, 0) == 0
    (sl,) = cast("list[dict[str, object]]", _end_row(run)["usage_slices"])
    assert (sl["run_id"], sl["account"]) == (run.files.name, run.request.account)
    assert (sl["units"], sl["allowance"], sl["basis"]) == (54534, None, "measured")
    assert [sl["reset_start"], sl["reset_end"]] == [resets_at - 18000.0, resets_at]


def test_codex_rollout_crossing_reset_splits_and_reconciles(tmp_path: Path) -> None:
    boundary = int(time.time() - 100.0)
    run, prepared = _setup_codex(tmp_path, 400.0, boundary, boundary + 18000)
    assert host_completion.finish(run, prepared, None, 0) == 0
    before, after = cast("list[dict[str, object]]", _end_row(run)["usage_slices"])
    assert (before["basis"], after["basis"]) == ("modeled", "modeled")
    assert (before["reset_end"], after["reset_start"]) == (float(boundary),) * 2
    assert cast("int", before["units"]) + cast("int", after["units"]) == 54534


def test_claude_transcript_window_measures_completed_run_slice(tmp_path: Path) -> None:
    run = make_run(tmp_path, harness="claude", claude_profile="primary", reason="x")
    run.started = time.time() - 10.0
    prepared = preparation(run)
    run.files.write("out", "Build finished.\n")
    resets_at = int(run.started) + 3600
    slug = re.sub(r"[^A-Za-z0-9]", "-", prepared.paths.worktree)
    project = run.home / ".claude/projects" / slug
    project.mkdir(parents=True)
    win = {"five_hour": {"resetsAt": resets_at}}
    ev = {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": win}}
    msg = {
        "type": "assistant",
        "message": {"id": "msg_1", "usage": {"input_tokens": 10, "output_tokens": 5}},
    }
    (project / "session-1.jsonl").write_text(
        json.dumps(msg) + "\n" + json.dumps(ev) + "\n"
    )
    assert host_completion.finish(run, prepared, None, 0) == 0
    row = _end_row(run)
    assert row["usage"]["source"] == "claude transcript"  # type: ignore[index]
    (sl,) = cast("list[dict[str, object]]", row["usage_slices"])
    assert (sl["units"], sl["basis"]) == (15, "measured")
    assert [sl["reset_start"], sl["reset_end"]] == [resets_at - 18000.0, resets_at]
