"""Integration tests for split plan-and-build execution."""

import math
import os
import shlex
import signal
import sys
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev.agent import credentials, process_group, runfiles
from tbhbdev.agent.model import RunPaths
from tbhbdev.agent.run_host import dispatcher as host_dispatcher
from tbhbdev.agent.run_host import execution as host_execution
from tbhbdev.agent.run_host import preflight as host_preflight
from tbhbdev.agent.run_host import state
from tbhbdev.testing.builders.agent_host_example import make_run
from tbhbdev.testing.files import read_jsonl

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

pytestmark = pytest.mark.usefixtures("host_run")


def _run_split(
    tmp_path: Path,
    mocker: MockerFixture,
    *,
    plan: tuple[int, int] = (0, 1),
    extra: tuple[str, str] = ("", ""),
    timeout: int | None = None,
) -> tuple[int, state.Run, Path]:
    plan_exit, plan_files = plan
    plan_extra, build_extra = extra
    run = make_run(
        tmp_path,
        harness="claude",
        claude_profile="primary",
        reason="split",
        plan_model="claude-opus-4-6",
        model="claude-sonnet-4-6",
        timeout=timeout,
    )
    h, t = run.home, run.tmpdir
    paths = RunPaths(
        str(h),
        str(runfiles.private_dir(h / "worktree")),
        str(t),
        str(runfiles.private_dir(t.parent / "codex")),
        str(t / "audit"),
    )
    prepared = state.Prepared(
        paths, credentials.Delivery({}, None, claude_profile=None), None
    )
    record_file = tmp_path / "invocations.jsonl"
    bin_dir = runfiles.private_dir(tmp_path / "fake-bin")
    script, fake_claude = bin_dir / "claude.py", bin_dir / "claude"
    script.write_text(
        "import json, os, pathlib, signal, sys, time\na = sys.argv[1:]\n"
        'm, mod = a[a.index("--permission-mode") + 1], a[a.index("--model") + 1]\n'
        's = json.loads(a[a.index("--settings") + 1])\n'
        f"open({str(record_file)!r}, 'a').write(json.dumps("
        "{'mode': m, 'model': mod, 'settings': s, 'brief': sys.stdin.read()})+'\\n')\n"
        'if m == "plan":\n'
        '    p = pathlib.Path(s["plansDirectory"])\n'
        "    p.mkdir(parents=True, exist_ok=True)\n"
        '    (p / "ignored").mkdir(exist_ok=True)\n'
        f'    [(p / f"plan-{{i}}.md").write_text("# Plan\\n") '
        f"for i in range({plan_files})]\n"
        f"{plan_extra}"
        f"    sys.exit({plan_exit})\n" + build_extra
    )
    fake_claude.write_text(
        '#!/bin/sh\n[ "$1" = --version ] && exit 0\n'
        f'exec {shlex.quote(sys.executable)} {shlex.quote(str(script))} "$@"\n'
    )
    fake_claude.chmod(0o700)
    tools = host_preflight.host_tools
    orig = tools.resolve

    def resolve(t: str, p: str | None = None, *, follow_symlinks: bool = True) -> str:
        if t == "claude":
            return str(fake_claude)
        return orig(t, p, follow_symlinks=follow_symlinks)

    def skip(_r: state.Run, _p: state.Prepared, rc: int) -> int:
        return rc

    mocker.patch.object(tools, "resolve", autospec=True, side_effect=resolve)
    mocker.patch.object(process_group, "prepare", autospec=True, return_value=prepared)
    mocker.patch.object(host_execution, "_check", autospec=True, side_effect=skip)
    return host_execution.execute(run, "build the feature"), run, record_file


def test_split_build_writes_plan_and_passes_to_build(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    rc, run, record_file = _run_split(tmp_path, mocker)
    assert rc == 0
    assert math.isinf(run.deadline)
    plan_call, build_call = read_jsonl(record_file)
    assert (plan_call["mode"], plan_call["model"]) == ("plan", "claude-opus-4-6")
    expected_plan = run.files.path("plans") / "plan-0.md"
    settings = cast("dict[str, object]", plan_call["settings"])
    assert settings["plansDirectory"] == str(run.files.path("plans"))
    assert expected_plan.is_file()
    assert build_call["mode"] == "bypassPermissions"
    assert build_call["model"] == "claude-sonnet-4-6"
    brief = cast("str", build_call["brief"])
    assert str(expected_plan) in brief
    assert "carry out" in brief.lower()
    index = read_jsonl(run.files.root / runfiles.INDEX)
    sub_runs = cast("list[dict[str, object]]", index[-1]["runs"])
    assert [(s["phase"], s["model"]) for s in sub_runs] == [
        ("plan", "claude-opus-4-6"),
        ("build", "claude-sonnet-4-6"),
    ]


@pytest.mark.parametrize(
    ("plan_exit", "plan_files", "expected"),
    [
        (0, 0, (1, "wrote 0 plan files")),
        (0, 2, (1, "wrote 2 plan files")),
        (7, 0, (7, "harness exited 7")),
    ],
)
def test_split_build_stops_after_plan_failure(
    tmp_path: Path,
    mocker: MockerFixture,
    plan_exit: int,
    plan_files: int,
    expected: tuple[int, str],
) -> None:
    rc, run, record_file = _run_split(tmp_path, mocker, plan=(plan_exit, plan_files))
    assert rc == expected[0]
    assert [c["mode"] for c in read_jsonl(record_file)] == ["plan"]
    assert expected[1] in run.files.path("log").read_text().lower()


def test_split_build_handles_sighup_during_build_phase(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    build_extra = (
        'if m == "bypassPermissions":\n'
        "    os.kill(os.getppid(), signal.SIGHUP); time.sleep(5)\n"
    )
    ints = process_group.INTERRUPTS
    previous = {s: signal.signal(s, host_dispatcher.interrupt) for s in ints}
    try:
        rc, run, record_file = _run_split(tmp_path, mocker, extra=("", build_extra))
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    assert rc == 143
    assert run.files.path("exit_code").read_text() == "143\n"
    assert [c["mode"] for c in read_jsonl(record_file)] == ["plan", "bypassPermissions"]
    assert not process_group.cleaning()


def test_split_build_stops_on_sighup_during_planner_cleanup(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    orig_stop = process_group.stop_owned

    def stop_with_sighup(*args: object, **kwargs: object) -> bool:
        os.kill(os.getpid(), signal.SIGHUP)
        return orig_stop(*args, **kwargs)  # type: ignore[arg-type]

    mocker.patch.object(
        process_group, "stop_owned", autospec=True, side_effect=stop_with_sighup
    )
    ints = process_group.INTERRUPTS
    previous = {s: signal.signal(s, host_dispatcher.interrupt) for s in ints}
    try:
        rc, run, record_file = _run_split(tmp_path, mocker)
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    assert rc == 143
    assert run.files.path("exit_code").read_text() == "143\n"
    assert [c["mode"] for c in read_jsonl(record_file)] == ["plan"]
    assert not process_group.cleaning()


def test_split_build_shares_timeout_across_phases(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    rc, _, _ = _run_split(
        tmp_path,
        mocker,
        extra=(
            "    time.sleep(0.6)\n",
            'if m == "bypassPermissions":\n    time.sleep(0.7)\n',
        ),
        timeout=1,
    )
    assert rc == state.TIMEOUT_EXIT
