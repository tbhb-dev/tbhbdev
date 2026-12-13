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
from tbhbdev.agent.model import RunPaths
from tbhbdev.agent.run_host import dispatcher, execution, preflight, state
from tbhbdev.testing.builders.agent_host_example import make_run
from tbhbdev.testing.files import read_jsonl

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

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
    patch = mocker.patch.object
    ht, orig = preflight.host_tools, preflight.host_tools.resolve

    def res(k: str, *a: object, **kw: object) -> str:
        return str(fake) if k == "claude" else orig(k, *a, **kw)  # type: ignore[arg-type]

    def _skip(_r: state.Run, _p: state.Prepared, rc: int) -> int:
        return rc

    patch(ht, "resolve", autospec=True, side_effect=res)
    patch(process_group, "prepare", autospec=True, return_value=prep)
    patch(execution, "_check", autospec=True, side_effect=_skip)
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
    b_ex, patch = "", mocker.patch.object
    if case[0] == "plan":
        orig = process_group.stop_owned

        def _stop(*a: object, **kw: object) -> bool:
            os.kill(os.getpid(), signal.SIGHUP)
            return orig(*a, **kw)  # type: ignore[arg-type]

        patch(process_group, "stop_owned", autospec=True, side_effect=_stop)
    else:
        b_ex = 'if m!="plan":os.kill(os.getppid(),signal.SIGHUP);time.sleep(5)\n'
    prev = {s: signal.signal(s, dispatcher.interrupt) for s in process_group.INTERRUPTS}
    try:
        rc, run, rec = _run_split(tmp_path, mocker, extra=("", b_ex))
    finally:
        [signal.signal(num, handler) for num, handler in prev.items()]
    assert (rc, run.files.path("exit_code").read_text()) == (143, "143\n")
    modes = [c["mode"] for c in read_jsonl(rec)]
    assert (modes, process_group.cleaning()) == (case[1], False)


@pytest.mark.parametrize("slow_stop", [False, True])
def test_split_timeout(tmp_path: Path, mocker: MockerFixture, slow_stop: bool) -> None:
    patch = mocker.patch.object
    if slow_stop:
        orig = process_group.stop_owned

        def _slow(*a: object, **kw: object) -> bool:
            time.sleep(1.1)
            return orig(*a, **kw)  # type: ignore[arg-type]

        patch(process_group, "stop_owned", autospec=True, side_effect=_slow)
        extra, wanted = ("", ""), ["plan"]
    else:
        extra = (" time.sleep(0.6)\n", 'if m != "plan": time.sleep(0.7)\n')
        wanted = ["plan", "bypassPermissions"]
    rc, _, rec = _run_split(tmp_path, mocker, extra=extra, timeout=1)
    assert (rc, [c["mode"] for c in read_jsonl(rec)]) == (124, wanted)


def test_split_local_kill(tmp_path: Path, mocker: MockerFixture) -> None:
    seen, patch = threading.Event(), mocker.patch.object
    orig_k, orig_w = process_group.kill_recorded, execution.harness.wait_harness

    def _track(*a: object, **kw: object) -> int:
        try:
            return orig_k(*a, **kw)  # type: ignore[arg-type]
        except process_group.StaleGroupError:
            seen.set()
            raise

    patch(process_group, "kill_recorded", autospec=True, side_effect=_track)
    kill_rc: list[int] = []
    threads: list[threading.Thread] = []

    def _kill(r: state.Run, child: object) -> int:
        rc = orig_w(r, child)  # type: ignore[arg-type]
        assert r.files.path("phase").read_text() == "running"
        assert process_group.identity(process_group.read_record(r.files).pgid) is None
        t = threading.Thread(
            target=lambda: kill_rc.append(lifecycle.kill_local(r.files, 5))
        )
        threads.append(t)
        t.start()
        assert seen.wait(timeout=5)
        return rc

    patch(execution.harness, "wait_harness", autospec=True, side_effect=_kill)
    try:
        rc, run, rec = _run_split(tmp_path, mocker)
    finally:
        for t in threads:
            t.join(timeout=5)
    assert (kill_rc, rc, run.files.path("exit_code").read_text()) == ([0], 143, "143\n")
    assert [c["mode"] for c in read_jsonl(rec)] == ["plan"]
