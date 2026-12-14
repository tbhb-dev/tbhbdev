# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Subprocess tests for tbhbdev quota-protocol and gh-shim --reserve-only."""

import hashlib
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from subprocess import PIPE, Popen
from typing import cast

import pytest

from tbhbdev.testing.files import read_jsonl
from tbhbdev.testing.fixtures.fake_tool import pythonpath, write_fake

SRC = Path(__file__).resolve().parents[3] / "src"
SHIM_MARK = "# tbhbdev gh-shim (tbhbdev install)"
FAKE_GH = (
    "import json, os, sys\n"
    "here = os.path.dirname(os.path.abspath(__file__))\n"
    "open(os.path.join(here, 'gh.log'), 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
    "if sys.argv[1:] == ['api', 'rate_limit']:\n"
    "    core = os.path.join(here, 'core')\n"
    "    rem = json.loads(open(core).read()) if os.path.exists(core) else 5000\n"
    "    print(json.dumps({'resources': {'core': {'remaining': rem}}}))\n"
    "else:\n"
    "    sys.stdout.write('out:' + sys.stdin.read())\n"
)


@pytest.fixture
def env_root(tmp_path: Path) -> tuple[dict[str, str], Path, Path, Path, Path]:
    """Isolated environment, fake gh, and installed test shim."""
    prefixes = ("CLAUDE", "CODEX", "TBHB_", "TBHBDEV_RUN_", "ANTIGRAVITY_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(prefixes)}
    env["HOME"] = str(tmp_path / "home")
    env["XDG_DATA_HOME"] = str(tmp_path / "data")
    env["XDG_STATE_HOME"] = str(tmp_path / "state")
    env["XDG_CONFIG_HOME"] = str(tmp_path / "config")
    env["PYTHONPATH"] = pythonpath(SRC)
    real = tmp_path / "real"
    shim = tmp_path / "data" / "tbhbdev" / "agent-bin"
    state = tmp_path / "state" / "tbhbdev" / "gh-budget"
    config = tmp_path / "config" / "tbhbdev" / "config.toml"
    real.mkdir()
    shim.mkdir(parents=True)
    write_fake(real / "gh", FAKE_GH)
    (shim / "gh").write_text(
        f"#!/bin/sh\n{SHIM_MARK}\n"
        f"PYTHONPATH={shlex.quote(env['PYTHONPATH'])} "
        f'exec {shlex.quote(sys.executable)} -m tbhbdev gh-shim "$@"\n'
    )
    (shim / "gh").chmod(0o755)
    env["PATH"] = f"{shim}{os.pathsep}{real}"
    return env, real, shim, state, config


def _run(
    env: dict[str, str], *args: str, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "tbhbdev", *args],
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )


def _calls(real: Path) -> list[list[str]]:
    return cast("list[list[str]]", read_jsonl(real / "gh.log"))


def _payload(
    limit: object = 300,
    limit_origin: str = "default",
    floor: object = 1000,
    floor_origin: str = "default",
) -> str:
    return json.dumps(
        {
            "hourly_limit": limit,
            "hourly_limit_origin": limit_origin,
            "core_floor": floor,
            "core_floor_origin": floor_origin,
        }
    )


def test_quota_protocol_reports_version_without_state(
    env_root: tuple[dict[str, str], Path, Path, Path, Path],
) -> None:
    env, _, _, state, _ = env_root
    ok = _run(env, "quota-protocol")
    assert (ok.returncode, ok.stdout, ok.stderr) == (0, "1\n", "")
    bad = _run(env, "quota-protocol", "extra")
    assert bad.returncode == 2
    assert "usage: tbhbdev quota-protocol" in bad.stderr
    assert not state.exists()


def _pop(cmd: list[str], env: dict[str, str]) -> Popen[str]:
    return Popen(cmd, env=env, stdin=PIPE, stdout=PIPE, stderr=PIPE, text=True)


def test_reserve_only_enforced_values_and_origins(
    env_root: tuple[dict[str, str], Path, Path, Path, Path],
) -> None:
    env, real, _, state, config = env_root
    d, od, w, c = "default", "operator default", "worktree", str(config)
    op_lim, op_flr = f"{c}: [gh_budget] hourly_limit", f"{c}: [gh_budget] core_floor"

    def check(
        op_toml: str | None,
        req: tuple[int, str, int, str],
        core: str,
        want: tuple[str, str],
    ) -> None:
        config.unlink(missing_ok=True)
        (state / "core.json").unlink(missing_ok=True)
        if op_toml is not None:
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text(f"[gh_budget]\n{op_toml}\n")
        (real / "core").write_text(core)
        done = _run(
            {**env, "CODEX_THREAD_ID": "t1"},
            "gh-shim",
            "--reserve-only",
            stdin=_payload(*req),
        )
        assert done.returncode == 1
        assert f"hourly_limit={want[0]}" in done.stderr
        assert f"core_floor={want[1]}" in done.stderr

    c1 = (f"300 ({od} and {d})", f"1000 ({od} and {d})")
    c2 = (f"0 ({op_lim})", f"1000 ({od} and {d})")
    c3 = (f"0 ({w})", f"1000 ({od} and {d})")
    c4 = (f"0 ({op_lim})", f"1000 ({od})")
    c5 = (f"20 ({w})", f"1200 ({op_flr})")
    c6 = (f"20 ({op_lim})", f"1200 ({w})")
    c7 = (f"0 ({op_lim} and {w})", f"1200 ({op_flr} and {w})")
    check(None, (300, d, 1000, d), "999", c1)
    check("hourly_limit = 0", (300, d, 1000, d), "5000", c2)
    check("hourly_limit = 30", (0, w, 1000, d), "5000", c3)
    check("hourly_limit = 0", (40, "TBHBDEV_CONFIG", 900, "TBHBDEV_CONFIG"), "5000", c4)
    check("hourly_limit = 30\ncore_floor = 1200", (20, w, 1000, w), "1100", c5)
    check("hourly_limit = 20\ncore_floor = 1000", (30, w, 1200, w), "1100", c6)
    check("hourly_limit = 0\ncore_floor = 1200", (0, w, 1200, w), "1100", c7)


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        "{}",
        json.dumps({"hourly_limit": 1}),
        _payload(limit=-1),
        _payload(limit=True),
        _payload(limit=1, limit_origin=""),
        _payload(floor="0"),
    ],
)
def test_reserve_only_rejects_invalid_payload_before_state_changes(
    env_root: tuple[dict[str, str], Path, Path, Path, Path], raw: str
) -> None:
    env, real, _, state, _ = env_root
    done = _run({**env, "CLAUDECODE": "1"}, "gh-shim", "--reserve-only", stdin=raw)
    assert done.returncode == 1
    assert "invalid quota payload" in done.stderr
    assert not state.exists()
    assert _calls(real) == []


def test_reserve_only_rejects_invalid_and_unreadable_config_before_state_changes(
    env_root: tuple[dict[str, str], Path, Path, Path, Path],
) -> None:
    env, real, _, state, config = env_root
    session = {**env, "CLAUDECODE": "1"}
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("[gh_budget]\nhourly_limit = -1\n")
    bad = _run(session, "gh-shim", "--reserve-only", stdin=_payload())
    assert bad.returncode == 1
    assert "must be a whole number" in bad.stderr
    assert not state.exists()

    config.unlink()
    config.mkdir()
    unreadable = _run(session, "gh-shim", "--reserve-only", stdin=_payload())
    assert unreadable.returncode == 1
    assert unreadable.stderr.startswith("gh-shim: refused,")
    config.rmdir()
    config.write_bytes(b"\xff")
    bad_utf8 = _run(session, "gh-shim", "--reserve-only", stdin=_payload())
    assert bad_utf8.returncode == 1
    assert "cannot parse" in bad_utf8.stderr
    assert not state.exists()
    assert _calls(real) == []


def test_reserve_only_rejects_extra_args_and_missing_gh(
    env_root: tuple[dict[str, str], Path, Path, Path, Path],
) -> None:
    env, _, shim, _, _ = env_root
    extra = _run(env, "gh-shim", "--reserve-only", "extra")
    assert extra.returncode == 2
    assert "usage: tbhbdev gh-shim --reserve-only" in extra.stderr
    no_gh = _run(
        {**env, "CLAUDECODE": "1", "PATH": str(shim)},
        "gh-shim",
        "--reserve-only",
        stdin=_payload(),
    )
    assert no_gh.returncode == 127
    assert "no gh on PATH besides the shim" in no_gh.stderr


def test_reserve_only_succeeds_outside_session_without_state_or_config(
    env_root: tuple[dict[str, str], Path, Path, Path, Path],
) -> None:
    env, real, _, state, config = env_root
    config.parent.mkdir(parents=True, exist_ok=True)
    config.mkdir()
    done = _run(env, "gh-shim", "--reserve-only", stdin=_payload())
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
    assert not state.exists()
    assert _calls(real) == []


def test_reserve_only_marker_only_session_and_ordinary_forwarding(
    env_root: tuple[dict[str, str], Path, Path, Path, Path],
) -> None:
    env, _, shim, state, config = env_root
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("[gh_budget]\nhourly_limit = 2\n")
    session = {**env, "CLAUDECODE": "1"}
    res = _run(session, "gh-shim", "--reserve-only", stdin=_payload(limit=2, floor=10))
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")
    fwd = subprocess.run(
        [str(shim / "gh"), "pr", "view", "1"],
        env=session,
        input="in",
        capture_output=True,
        text=True,
        check=False,
    )
    assert (fwd.returncode, fwd.stdout, fwd.stderr) == (0, "out:in", "")
    third = _run(
        session, "gh-shim", "--reserve-only", stdin=_payload(limit=2, floor=10)
    )
    assert third.returncode == 1
    assert "budget of 2 per hour" in third.stderr
    record = state / f"{hashlib.sha256(b'unknown').hexdigest()}.json"
    assert len(json.loads(record.read_text())["calls"]) == 2


def test_reserve_only_and_shim_race_for_last_slot(
    env_root: tuple[dict[str, str], Path, Path, Path, Path],
) -> None:
    env, _, shim, state, config = env_root
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("[gh_budget]\nhourly_limit = 1\ncore_floor = 10\n")
    session = {**env, "CODEX_THREAD_ID": "race"}
    p_res = _pop(
        [sys.executable, "-m", "tbhbdev", "gh-shim", "--reserve-only"], session
    )
    p_shim = _pop([str(shim / "gh"), "pr", "view", "1"], session)
    p_res.communicate(_payload(limit=1, floor=10))
    p_shim.communicate("in")
    assert sorted([p_res.returncode, p_shim.returncode]) == [0, 1]
    record = state / f"{hashlib.sha256(b'CODEX_THREAD_ID=race').hexdigest()}.json"
    assert len(json.loads(record.read_text())["calls"]) == 1
