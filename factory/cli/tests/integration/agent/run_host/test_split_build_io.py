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
    run = make_run(
        tmp_path,
        harness="claude",
        claude_profile="primary",
        reason="split",
        plan_model="claude-opus-4-6",
        model="claude-sonnet-4-6",
        timeout=timeout,
    )
    h, t, d = run.home, run.tmpdir, runfiles.private_dir
    paths = RunPaths(
        str(h),
        str(d(h / "worktree")),
        str(t),
        str(d(t.parent / "codex")),
        str(t / "audit"),
    )
    prepared = state.Prepared(
        paths, credentials.Delivery({}, None, claude_profile=None), None
    )
    record_file, fake_claude = (
        tmp_path / "invocations.jsonl",
        d(tmp_path / "bin") / "claude",
    )
    code = (
        "import json, os, pathlib, signal, sys, time\na = sys.argv[1:]\n"
        'm, mod = a[a.index("--permission-mode") + 1], a[a.index("--model") + 1]\n'
        's = json.loads(a[a.index("--settings") + 1])\n'
        f"open({str(record_file)!r}, 'a').write(json.dumps({{'mode': m, "
        "'model': mod, 'settings': s, 'brief': sys.stdin.read()})+'\\n')\n"
        'if m == "plan":\n'
        '    p = pathlib.Path(s["plansDirectory"])\n'
        '    (p / "ignored").mkdir(parents=True, exist_ok=True)\n'
        f'    [(p / f"plan-{{i}}.md").write_text("# Plan\\n") '
        f"for i in range({plan[1]})]\n"
        f"{extra[0]}    sys.exit({plan[0]})\n{extra[1]}"
    )
    fake_claude.write_text(
        '#!/bin/sh\n[ "$1" = --version ] && exit 0\n'
        f'exec {shlex.quote(sys.executable)} -c {shlex.quote(code)} "$@"\n'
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
    assert cast("dict[str, object]", plan_call["settings"])["plansDirectory"] == str(
        run.files.path("plans")
    )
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


@pytest.mark.parametrize(
    ("plan", "code", "msg"),
    [
        ((0, 0), 1, "wrote 0 plan files"),
        ((0, 2), 1, "wrote 2 plan files"),
        ((7, 0), 7, "harness exited 7"),
    ],
)
def test_split_build_stops_after_plan_failure(
    tmp_path: Path, mocker: MockerFixture, plan: tuple[int, int], code: int, msg: str
) -> None:
    rc, run, record_file = _run_split(tmp_path, mocker, plan=plan)
    assert rc == code
    assert [c["mode"] for c in read_jsonl(record_file)] == ["plan"]
    assert msg in run.files.path("log").read_text().lower()


@pytest.mark.parametrize("during", ["build", "plan_cleanup"])
def test_split_build_stops_on_sighup(
    tmp_path: Path, mocker: MockerFixture, during: str
) -> None:
    if during == "plan_cleanup":
        orig = process_group.stop_owned

        def stop(*a: object, **kw: object) -> bool:
            os.kill(os.getpid(), signal.SIGHUP)
            return orig(*a, **kw)  # type: ignore[arg-type]

        mocker.patch.object(
            process_group, "stop_owned", autospec=True, side_effect=stop
        )
        build_extra, expected = "", ["plan"]
    else:
        build_extra = (
            'if m == "bypassPermissions":\n'
            "    os.kill(os.getppid(), signal.SIGHUP); time.sleep(5)\n"
        )
        expected = ["plan", "bypassPermissions"]
    previous = {
        s: signal.signal(s, host_dispatcher.interrupt) for s in process_group.INTERRUPTS
    }
    try:
        rc, run, record_file = _run_split(tmp_path, mocker, extra=("", build_extra))
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    assert rc == 143
    assert run.files.path("exit_code").read_text() == "143\n"
    assert [c["mode"] for c in read_jsonl(record_file)] == expected
    assert not process_group.cleaning()


def test_split_build_shares_timeout_across_phases(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    extra = (
        "    time.sleep(0.6)\n",
        'if m == "bypassPermissions":\n    time.sleep(0.7)\n',
    )
    assert _run_split(tmp_path, mocker, extra=extra, timeout=1)[0] == state.TIMEOUT_EXIT
