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
    p = RunPaths(str(h), str(d(h / "w")), str(t), str(d(t.parent / "c")), str(t / "a"))
    prep = state.Prepared(p, credentials.Delivery({}, None, claude_profile=None), None)
    rec, fake = tmp_path / "inv.jsonl", d(tmp_path / "bin") / "claude"
    fake.write_text(
        '#!/bin/sh\n[ "$1" = --version ] && exit 0\n'
        f"exec {shlex.quote(sys.executable)} -c "
        + shlex.quote(
            "import json,os,pathlib,signal,sys,time;a=sys.argv[1:]\n"
            'm,mod,s=a[a.index("--permission-mode")+1],a[a.index("--model")+1],'
            'json.loads(a[a.index("--settings")+1])\n'
            f"open({str(rec)!r},'a').write(json.dumps({{'mode':m,'model':mod,"
            "'settings':s,'brief':sys.stdin.read()})+'\\n')\n"
            'if m=="plan":\n p=pathlib.Path(s["plansDirectory"]);'
            '(p/"ignored").mkdir(parents=True,exist_ok=True);'
            f'[(p/f"plan-{{i}}.md").write_text("# P\\n") for i in range({plan[1]})]\n'
            f"{extra[0]} sys.exit({plan[0]})\n{extra[1]}"
        )
        + ' "$@"\n'
    )
    fake.chmod(0o700)
    ht = preflight.host_tools
    orig = ht.resolve

    def resolve(t: str, p: str | None = None, *, follow_symlinks: bool = True) -> str:
        return (
            str(fake) if t == "claude" else orig(t, p, follow_symlinks=follow_symlinks)
        )

    def skip(_r: state.Run, _p: state.Prepared, rc: int) -> int:
        return rc

    mocker.patch.object(ht, "resolve", autospec=True, side_effect=resolve)
    mocker.patch.object(process_group, "prepare", autospec=True, return_value=prep)
    mocker.patch.object(execution, "_check", autospec=True, side_effect=skip)
    return execution.execute(run, "build the feature"), run, rec


def test_split_build_writes_plan_and_passes_to_build(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    rc, run, rec = _run_split(tmp_path, mocker)
    plan_dir = run.files.path("plans")
    assert (rc, math.isinf(run.deadline)) == (0, True)
    assert (plan_dir / "plan-0.md").is_file()
    p, b = read_jsonl(rec)
    assert (p["mode"], p["model"]) == ("plan", "claude-opus-4-6")
    assert b["mode"] == "bypassPermissions"
    assert b["model"] == "claude-sonnet-4-6"
    assert cast("dict[str, object]", p["settings"])["plansDirectory"] == str(plan_dir)
    assert str(plan_dir / "plan-0.md") in cast("str", b["brief"])
    runs = read_jsonl(run.files.root / runfiles.INDEX)[-1]["runs"]
    assert [(r["phase"], r["model"]) for r in cast("list[dict[str, str]]", runs)] == [
        ("plan", "claude-opus-4-6"),
        ("build", "claude-sonnet-4-6"),
    ]


@pytest.mark.parametrize(
    ("plan", "code", "msg"),
    [((0, 0), 1, "0 plan"), ((0, 2), 1, "2 plan"), ((7, 0), 7, "exited 7")],
)
def test_split_build_stops_after_plan_failure(
    tmp_path: Path, mocker: MockerFixture, plan: tuple[int, int], code: int, msg: str
) -> None:
    rc, run, rec = _run_split(tmp_path, mocker, plan=plan)
    assert (rc, [c["mode"] for c in read_jsonl(rec)]) == (code, ["plan"])
    assert msg in run.files.path("log").read_text().lower()


@pytest.mark.parametrize(
    ("during", "expected"),
    [("plan", ["plan"]), ("build", ["plan", "bypassPermissions"])],
)
def test_split_build_stops_on_sighup(
    tmp_path: Path, mocker: MockerFixture, during: str, expected: list[str]
) -> None:
    build_extra = ""
    if during == "plan":
        orig = process_group.stop_owned

        def stop(*a: object, **kw: object) -> bool:
            os.kill(os.getpid(), signal.SIGHUP)
            return orig(*a, **kw)  # type: ignore[arg-type]

        mocker.patch.object(
            process_group, "stop_owned", autospec=True, side_effect=stop
        )
    else:
        build_extra = 'if m!="plan":os.kill(os.getppid(),signal.SIGHUP);time.sleep(5)\n'
    prev = {s: signal.signal(s, dispatcher.interrupt) for s in process_group.INTERRUPTS}
    try:
        rc, run, rec = _run_split(tmp_path, mocker, extra=("", build_extra))
    finally:
        for num, handler in prev.items():
            signal.signal(num, handler)
    assert (rc, run.files.path("exit_code").read_text()) == (143, "143\n")
    modes = [c["mode"] for c in read_jsonl(rec)]
    assert (modes, process_group.cleaning()) == (expected, False)


def test_split_build_shares_timeout_across_phases(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    extra = (" time.sleep(0.6)\n", 'if m != "plan": time.sleep(0.7)\n')
    assert _run_split(tmp_path, mocker, extra=extra, timeout=1)[0] == state.TIMEOUT_EXIT
