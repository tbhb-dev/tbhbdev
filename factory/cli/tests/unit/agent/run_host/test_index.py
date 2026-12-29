"""Run index fields and status are derived from supplied values."""

import pytest

from tbhbdev.agent.decisions import request
from tbhbdev.agent.run_host.index import IndexRun, index_entry
from tbhbdev.testing.builders.run_request import BUILD


@pytest.mark.parametrize("rc", [None, 0, 7])
def test_index_entry_contains_the_run_and_outcome(rc: int | None) -> None:
    value = request.parse(
        BUILD | {"unsandboxed": True, "authorized_by": "example/repo#1"}
    )
    run = IndexRun(value, "sample", "example", 10.0, "/repo", "primary")
    ended = None if rc is None else 11.0
    entry = index_entry(run, rc, ended=ended)
    assert entry["run"] == "sample"
    assert entry["host"] == "example"
    assert entry["worktree"] == "/repo"
    assert entry["repo"] == value.repo
    assert entry["profile"] == value.profile.value
    assert entry["effort"] == value.effort
    assert entry["started"] == 10.0
    assert entry["ended"] == ended
    assert entry["exit_code"] == rc
    assert entry["claude_profile"] == "primary"
    assert entry["state"] == ("running" if rc is None else "ended")
    assert "plan_model" not in entry
    assert "afakt" not in entry


@pytest.mark.parametrize("rc", [None, 0])
def test_index_entry_records_plan_model_when_set(rc: int | None) -> None:
    value = request.parse(
        BUILD
        | {
            "harness": "claude",
            "claude_profile": "primary",
            "reason": "split",
            "plan_model": "claude-opus-4-6",
            "unsandboxed": True,
        }
    )
    run = IndexRun(value, "sample", "example", 10.0, "/repo", "primary")
    entry = index_entry(run, rc, ended=None if rc is None else 11.0)
    assert entry["plan_model"] == "claude-opus-4-6"


@pytest.mark.parametrize("trace_id", [None, "4bf92f3577b34da6a3ce929d0e0e4736"])
def test_index_entry_holds_the_trace_id(trace_id: str | None) -> None:
    run = IndexRun(
        request.parse(BUILD), "sample", "example", 10.0, "/repo", None, trace_id
    )
    assert index_entry(run, None, ended=None)["trace_id"] == trace_id
