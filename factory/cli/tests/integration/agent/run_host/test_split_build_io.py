"""Integration tests for split plan-and-build execution."""

import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

from run_host_fixtures import HOST_FIXTURES, preparation

from tbhbdev.agent import process_group, push, runfiles
from tbhbdev.agent.run_host import execution as host_execution
from tbhbdev.agent.run_host import preflight as host_preflight
from tbhbdev.testing.builders.agent_host_example import constant, make_run
from tbhbdev.testing.files import read_jsonl

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import ExitStack

    import pytest

    from tbhbdev.agent.run_host import state

__all__ = ["pytestmark"]
pytestmark = HOST_FIXTURES


def _run_split(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, write_plan: bool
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
    bin_dir = run.home.parent / "host-bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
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
        f"#!{sys.executable}\nimport json, pathlib, sys\na = sys.argv[1:]\n"
        'mode, model = a[a.index("--permission-mode") + 1], a[a.index("--model") + 1]\n'
        's = json.loads(a[a.index("--settings") + 1])\n'
        f"with open({str(record_file)!r}, 'a', encoding='utf-8') as out:\n"
        "    out.write(json.dumps({'mode': mode, 'model': model, "
        "'settings': s, 'brief': sys.stdin.read()}) + '\\n')\n" + plan_line,
        encoding="utf-8",
    )
    fake_claude.chmod(0o700)
    orig = host_preflight.host_tools.resolve

    def resolve(t: str, p: str | None = None, *, follow_symlinks: bool = True) -> str:
        if t == "claude":
            return str(fake_claude)
        return orig(t, p, follow_symlinks=follow_symlinks)

    def skip_check(_r: state.Run, _p: state.Prepared, rc: int) -> int:
        return rc

    def direct_push(
        r: state.Run,
        p: state.Prepared,
        s: ExitStack,
        launch: Callable[[state.Run, state.Prepared, ExitStack], int],
    ) -> int:
        return launch(r, p, s)

    monkeypatch.setattr(host_preflight.host_tools, "resolve", resolve)
    monkeypatch.setattr(process_group, "prepare", constant(prepared))
    monkeypatch.setattr(host_execution, "_check", skip_check)
    monkeypatch.setattr(push, "run", direct_push)
    return host_execution.execute(run, "build the feature"), run, record_file


def test_split_build_writes_plan_and_passes_to_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rc, run, record_file = _run_split(tmp_path, monkeypatch, write_plan=True)
    assert rc == 0
    plan_call, build_call = read_jsonl(record_file)
    assert (plan_call["mode"], plan_call["model"]) == ("plan", "claude-opus-4-6")
    expected_plan = run.files.path("plans") / "my-plan.md"
    plans_dir = str(run.files.path("plans"))
    assert (
        cast("dict[str, object]", plan_call["settings"])["plansDirectory"] == plans_dir
    )
    assert expected_plan.is_file()
    build_pair = (build_call["mode"], build_call["model"])
    assert build_pair == ("bypassPermissions", "claude-sonnet-4-6")
    brief = cast("str", build_call["brief"])
    assert str(expected_plan) in brief
    assert "carry out" in brief.lower()
    entry = read_jsonl(run.files.root / runfiles.INDEX)[-1]
    sub_runs = cast("list[dict[str, object]]", entry["runs"])
    got = [(s["phase"], s["model"]) for s in sub_runs]
    assert got == [("plan", "claude-opus-4-6"), ("build", "claude-sonnet-4-6")]


def test_split_build_stops_when_planning_writes_no_plan_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rc, run, record_file = _run_split(tmp_path, monkeypatch, write_plan=False)
    assert rc == 1
    assert [c["mode"] for c in read_jsonl(record_file)] == ["plan"]
    assert "wrote 0 plan files" in run.files.path("log").read_text().lower()
