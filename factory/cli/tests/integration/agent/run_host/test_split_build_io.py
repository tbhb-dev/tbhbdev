"""Integration tests for split plan-and-build execution."""

import os
import shlex
import signal
import sys
import threading
import time
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev.agent import credentials, lifecycle, process_group, runfiles
from tbhbdev.agent.model import Invalid, RunPaths
from tbhbdev.agent.run_host import dispatcher, execution, preflight, state
from tbhbdev.testing.builders.agent_host_example import make_run
from tbhbdev.testing.files import read_jsonl

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

    from tbhbdev.agent.decisions.run_state import Group

pytestmark = pytest.mark.usefixtures("host_run")


def _run_split(
    tmp_path: Path,
    mocker: MockerFixture,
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
    p = RunPaths(str(h), str(d(h / "w")), str(t), str(d(t.parent / "c")), str(t / "a"))
    prep = state.Prepared(p, credentials.Delivery({}, None, claude_profile=None), None)
    rec, fake = tmp_path / "inv.jsonl", d(tmp_path / "bin") / "claude"
    script = (
        "import json,os,pathlib,signal,sys,time;a=sys.argv[1:]\n"
        'm,mod=a[a.index("--permission-mode")+1],a[a.index("--model")+1]\n'
        's=json.loads(a[a.index("--settings")+1])\n'
        f"open({str(rec)!r},'a').write(json.dumps({{'mode':m,'model':mod,"
        "'settings':s,'brief':sys.stdin.read()})+'\\n')\n"
        'if m=="plan":\n p=pathlib.Path(s["plansDirectory"]);(p/"ignored").mkdir();'
        f'[(p/f"plan-{{i}}.md").write_text("# P\\n") for i in range({plan[1]})]\n'
        f"{extra[0]} sys.exit({plan[0]})\n{extra[1]}"
    )
    fake.write_text(
        '#!/bin/sh\n[ "$1" = --version ] && exit 0\n'
        f'exec {shlex.quote(sys.executable)} -c {shlex.quote(script)} "$@"\n'
    )
    fake.chmod(0o700)
    ht, orig = preflight.host_tools, preflight.host_tools.resolve

    def res(k: str, q: str | None = None, *, follow_symlinks: bool = True) -> str:
        return (
            str(fake) if k == "claude" else orig(k, q, follow_symlinks=follow_symlinks)
        )

    def _skip(_r: state.Run, _p: state.Prepared, rc: int) -> int:
        return rc

    mocker.patch.object(ht, "resolve", autospec=True, side_effect=res)
    mocker.patch.object(process_group, "prepare", autospec=True, return_value=prep)
    mocker.patch.object(execution, "_check", autospec=True, side_effect=_skip)
    with runfiles.locked(run.files.path("run.lock")):
        return execution.execute(run, "build the feature"), run, rec


def test_split_handoff(tmp_path: Path, mocker: MockerFixture) -> None:
    rc, run, rec = _run_split(tmp_path, mocker)
    pdir = run.files.path("plans")
    assert (rc, run.deadline, (pdir / "plan-0.md").is_file()) == (0, float("inf"), True)
    p, b = read_jsonl(rec)
    assert (p["mode"], p["model"]) == ("plan", "claude-opus-4-6")
    assert (b["mode"], b["model"]) == ("bypassPermissions", "claude-sonnet-4-6")
    assert cast("dict[str, object]", p["settings"])["plansDirectory"] == str(pdir)
    assert str(pdir / "plan-0.md") in cast("str", b["brief"])
    idx = read_jsonl(run.files.root / runfiles.INDEX)[-1]["runs"]
    runs = [(r["phase"], r["model"]) for r in cast("list[dict[str, str]]", idx)]
    assert runs == [("plan", "claude-opus-4-6"), ("build", "claude-sonnet-4-6")]


@pytest.mark.parametrize(
    "case", [((0, 0), 1, "0 plan"), ((0, 2), 1, "2 plan"), ((7, 0), 7, "exited 7")]
)
def test_split_plan_failure(
    tmp_path: Path, mocker: MockerFixture, case: tuple[tuple[int, int], int, str]
) -> None:
    rc, run, rec = _run_split(tmp_path, mocker, plan=case[0])
    assert (rc, [c["mode"] for c in read_jsonl(rec)]) == (case[1], ["plan"])
    assert case[2] in run.files.path("log").read_text().lower()


@pytest.mark.parametrize(
    "case", [("plan", ["plan"]), ("build", ["plan", "bypassPermissions"])]
)
def test_split_sighup(
    tmp_path: Path, mocker: MockerFixture, case: tuple[str, list[str]]
) -> None:
    b_ex = ""
    if case[0] == "plan":
        orig = process_group.stop_owned

        def _stop(*a: object, **kw: object) -> bool:
            os.kill(os.getpid(), signal.SIGHUP)
            return orig(*a, **kw)  # type: ignore[arg-type]

        mocker.patch.object(
            process_group, "stop_owned", autospec=True, side_effect=_stop
        )
    else:
        b_ex = 'if m!="plan":os.kill(os.getppid(),signal.SIGHUP);time.sleep(5)\n'
    prev = {s: signal.signal(s, dispatcher.interrupt) for s in process_group.INTERRUPTS}
    try:
        rc, run, rec = _run_split(tmp_path, mocker, extra=("", b_ex))
    finally:
        for num, handler in prev.items():
            signal.signal(num, handler)
    assert (rc, run.files.path("exit_code").read_text()) == (143, "143\n")
    modes = [c["mode"] for c in read_jsonl(rec)]
    assert (modes, process_group.cleaning()) == (case[1], False)


def test_split_shares_timeout(tmp_path: Path, mocker: MockerFixture) -> None:
    extra = (" time.sleep(0.6)\n", 'if m != "plan": time.sleep(0.7)\n')
    assert _run_split(tmp_path, mocker, extra=extra, timeout=1)[0] == 124


def test_split_skips_build_on_timeout(tmp_path: Path, mocker: MockerFixture) -> None:
    orig = process_group.stop_owned

    def _slow(*a: object, **kw: object) -> bool:
        time.sleep(1.1)
        return orig(*a, **kw)  # type: ignore[arg-type]

    mocker.patch.object(process_group, "stop_owned", autospec=True, side_effect=_slow)
    rc, _, rec = _run_split(tmp_path, mocker, timeout=1)
    assert (rc, [c["mode"] for c in read_jsonl(rec)]) == (124, ["plan"])


def test_split_local_kill_during_planner_exit(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    stale_seen = threading.Event()
    orig_kill = process_group.kill_recorded

    def _track(files: runfiles.RunFiles, recorded: Group) -> int:
        try:
            return orig_kill(files, recorded)
        except process_group.StaleGroupError:
            stale_seen.set()
            raise

    mocker.patch.object(
        process_group, "kill_recorded", autospec=True, side_effect=_track
    )
    orig_wait = execution.harness.wait_harness
    kill_rc: list[int] = []
    kill_err: list[Exception] = []
    threads: list[threading.Thread] = []

    def _kill_after_wait(r: state.Run, child: object) -> int:
        rc = orig_wait(r, child)  # type: ignore[arg-type]
        assert r.files.path("phase").read_text() == "running"
        pgid = process_group.read_record(r.files).pgid
        assert process_group.identity(pgid) is None

        def _run_kill() -> None:
            try:
                kill_rc.append(lifecycle.kill_local(r.files, 5))
            except (Invalid, OSError, ValueError) as exc:
                kill_err.append(exc)

        thread = threading.Thread(target=_run_kill)
        threads.append(thread)
        thread.start()
        assert stale_seen.wait(timeout=5)
        return rc

    mocker.patch.object(
        execution.harness,
        "wait_harness",
        autospec=True,
        side_effect=_kill_after_wait,
    )
    try:
        rc, run, rec = _run_split(tmp_path, mocker)
    finally:
        for thread in threads:
            thread.join(timeout=5)
    assert not kill_err
    assert kill_rc == [0]
    assert (rc, run.files.path("exit_code").read_text()) == (143, "143\n")
    assert [c["mode"] for c in read_jsonl(rec)] == ["plan"]
