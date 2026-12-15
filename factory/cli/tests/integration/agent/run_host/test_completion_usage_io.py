"""Provider rollout and transcript usage slice tests for host completion."""

import json
import time
from pathlib import Path
from typing import cast

import pytest

from tbhbdev.agent import credentials, runfiles
from tbhbdev.agent.run_host import completion as host_completion
from tbhbdev.agent.run_host import state, usage_slices
from tbhbdev.agent.run_host.paths import planned_paths
from tbhbdev.testing.builders.agent_host_example import make_run

__all__ = ["pytestmark"]
pytestmark = pytest.mark.usefixtures("host_run")


def _codex_ev(resets_at: int) -> str:
    lim = {"primary": {"window_minutes": 300, "resets_at": resets_at}}
    return json.dumps(
        {"type": "event_msg", "payload": {"type": "token_count", "rate_limits": lim}}
    )


def _prepare(run: state.Run) -> state.Prepared:
    d = credentials.Delivery({}, None, claude_profile=None)
    return state.Prepared(planned_paths(run), d, None)


def _finish_codex(
    tmp_path: Path, offset: float, *resets: int, log: str = "tokens used\n54,534\n"
) -> tuple[state.Run, list[dict[str, object]]]:
    run = make_run(tmp_path)
    run.started = time.time() - offset
    prepared = _prepare(run)
    run.files.write("log", log)
    sessions = Path(prepared.paths.codex_home) / "sessions"
    sessions.mkdir(parents=True)
    if resets:
        (sessions / "rollout-1.jsonl").write_text(
            "\n".join(_codex_ev(v) for v in resets) + "\n"
        )
    if len(resets) == 1:
        (tmp_path / "out.jsonl").write_text(_codex_ev(resets[0] + 99999) + "\n")
        sub = f"tbhbdev/sessions/kept/{run.files.name}/codex"
        kept = runfiles.state_home(run.home) / sub
        kept.mkdir(parents=True)
        (kept / "rollout-link.jsonl").symlink_to(tmp_path / "out.jsonl")
    assert host_completion.finish(run, prepared, None, 0) == 0
    row = runfiles.latest(run.files.root)[run.files.name]
    return run, cast("list[dict[str, object]]", row["usage_slices"])


def test_codex_rollout_windows_measure_and_split_run_slices(tmp_path: Path) -> None:
    resets_at = int(time.time()) + 3600
    run, (sl,) = _finish_codex(tmp_path / "one", 10.0, resets_at)
    assert (sl["run_id"], sl["account"]) == (run.files.name, run.request.account)
    assert (sl["units"], sl["allowance"], sl["basis"]) == (54534, None, "measured")
    assert [sl["reset_start"], sl["reset_end"]] == [resets_at - 18000.0, resets_at]

    boundary = int(time.time() - 100.0)
    _, crossing = _finish_codex(tmp_path / "two", 400.0, boundary, boundary + 18000)
    before, after = crossing
    assert (before["basis"], after["basis"]) == ("modeled", "modeled")
    assert (before["reset_end"], after["reset_start"]) == (float(boundary),) * 2
    assert cast("int", before["units"]) + cast("int", after["units"]) == 54534
    modeled = [usage_slices.Slice(**item) for item in crossing]  # type: ignore[arg-type]
    assert usage_slices.measured_units(modeled) == 0


@pytest.mark.parametrize(
    ("reset_delta", "log"),
    [
        (None, "tokens used\n54,534\n"),
        (-10, "tokens used\n54,534\n"),
        (3600, ""),
    ],
    ids=["missing_rollout", "incomplete_coverage", "reset_without_tokens"],
)
def test_codex_missing_or_incomplete_evidence_exports_unmeasured_slice(
    tmp_path: Path, reset_delta: int | None, log: str
) -> None:
    resets = () if reset_delta is None else (int(time.time()) + reset_delta,)
    run, (sl,) = _finish_codex(tmp_path, 10.0, *resets, log=log)
    assert sl == {
        "run_id": run.files.name,
        "account": run.request.account,
        "units": None,
        "allowance": None,
        "reset_start": None,
        "reset_end": None,
        "basis": "unmeasured",
    }
