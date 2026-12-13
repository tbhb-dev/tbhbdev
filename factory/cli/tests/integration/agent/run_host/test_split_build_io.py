"""Integration tests for split plan-and-build execution."""

import signal
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, cast

from run_host_fixtures import HOST_FIXTURES, preparation

from tbhbdev.agent import process_group, runfiles
from tbhbdev.agent.run_host import dispatcher as host_dispatcher
from tbhbdev.agent.run_host import execution as host_execution
from tbhbdev.agent.run_host import preflight as host_preflight
from tbhbdev.testing.builders.agent_host_example import constant, make_run
from tbhbdev.testing.files import read_jsonl

if TYPE_CHECKING:
    import pytest

    from tbhbdev.agent.run_host import state

__all__ = ["pytestmark"]
pytestmark = HOST_FIXTURES


def _run_split(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    write_plan: bool = True,
    build_extra: str = "",
) -> tuple[int, state.Run, Path]:
    run = make_run(
        tmp_path,
        harness="claude",
        claude_profile="primary",
        reason="split",
        plan_model="claude-opus-4-6",
        model="claude-sonnet-4-6",
    )
    prepared = preparation(run)
    Path(prepared.paths.worktree).mkdir(parents=True, exist_ok=True)
    record_file = tmp_path / "invocations.jsonl"
    bin_dir = runfiles.private_dir(run.home.parent / "host-bin")
    fake_claude = bin_dir / "claude"
    plan_line = (
        'if mode == "plan":\n'
        '    p = pathlib.Path(s["plansDirectory"])\n'
        "    p.mkdir(parents=True, exist_ok=True)\n"
        '    (p / "my-plan.md").write_text("# Plan\\n", encoding="utf-8")\n'
        if write_plan
        else ""
    )
    fake_claude.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, signal, sys, time\na = sys.argv[1:]\n"
        'mode, model = a[a.index("--permission-mode") + 1], a[a.index("--model") + 1]\n'
        's = json.loads(a[a.index("--settings") + 1])\n'
        f"with open({str(record_file)!r}, 'a', encoding='utf-8') as out:\n"
        "    out.write(json.dumps({'mode': mode, 'model': model, "
        "'settings': s, 'brief': sys.stdin.read()}) + '\\n')\n"
        + plan_line
        + build_extra,
        encoding="utf-8",
    )
    fake_claude.chmod(0o700)
    orig = host_preflight.host_tools.resolve

    def resolve(t: str, p: str | None = None, *, follow_symlinks: bool = True) -> str:
        return (
            str(fake_claude)
            if t == "claude"
            else orig(t, p, follow_symlinks=follow_symlinks)
        )

    def skip_check(_r: state.Run, _p: state.Prepared, rc: int) -> int:
        return rc

    monkeypatch.setattr(host_preflight.host_tools, "resolve", resolve)
    monkeypatch.setattr(process_group, "prepare", constant(prepared))
    monkeypatch.setattr(host_execution, "_check", skip_check)
    return host_execution.execute(run, "build the feature"), run, record_file


def test_split_build_writes_plan_and_passes_to_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, plan = time.monotonic, tmp_path / "runs/example.plans/my-plan.md"
    monkeypatch.setattr(
        time, "monotonic", lambda: real() + (20.0 if plan.exists() else 0.0)
    )
    rc, run, record_file = _run_split(tmp_path, monkeypatch)
    assert rc == 0
    plan_call, build_call = read_jsonl(record_file)
    assert (plan_call["mode"], plan_call["model"]) == ("plan", "claude-opus-4-6")
    expected_plan = run.files.path("plans") / "my-plan.md"
    settings = cast("dict[str, object]", plan_call["settings"])
    assert settings["plansDirectory"] == str(run.files.path("plans"))
    assert expected_plan == plan
    assert expected_plan.is_file()
    assert (build_call["mode"], build_call["model"]) == (
        "bypassPermissions",
        "claude-sonnet-4-6",
    )
    brief = cast("str", build_call["brief"])
    assert str(expected_plan) in brief
    assert "carry out" in brief.lower()
    sub_runs = cast(
        "list[dict[str, object]]",
        read_jsonl(run.files.root / runfiles.INDEX)[-1]["runs"],
    )
    assert [(s["phase"], s["model"]) for s in sub_runs] == [
        ("plan", "claude-opus-4-6"),
        ("build", "claude-sonnet-4-6"),
    ]


def test_split_build_stops_when_planning_writes_no_plan_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rc, run, record_file = _run_split(tmp_path, monkeypatch, write_plan=False)
    assert rc == 1
    assert [c["mode"] for c in read_jsonl(record_file)] == ["plan"]
    assert "wrote 0 plan files" in run.files.path("log").read_text().lower()


def test_split_build_handles_sighup_during_build_phase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build_extra = (
        'if mode == "bypassPermissions":\n'
        "    os.kill(os.getppid(), signal.SIGHUP)\n"
        "    time.sleep(5)\n"
    )
    previous = {
        s: signal.signal(s, host_dispatcher.interrupt) for s in process_group.INTERRUPTS
    }
    try:
        rc, run, record_file = _run_split(
            tmp_path, monkeypatch, build_extra=build_extra
        )
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    assert rc == 143
    assert run.files.path("exit_code").read_text() == "143\n"
    assert [c["mode"] for c in read_jsonl(record_file)] == [
        "plan",
        "bypassPermissions",
    ]
    assert not process_group.cleaning()
