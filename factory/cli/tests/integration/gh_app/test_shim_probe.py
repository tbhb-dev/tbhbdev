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

import pytest
from fake_tool import pythonpath, write_fake

SRC = Path(__file__).resolve().parents[3] / "src"
SHIM_MARK = "# tbhbdev alpha gh-shim (tbhbdev alpha install)"
DROP_VARS = (
    "ANTIGRAVITY_CONVERSATION_ID",
    "CLAUDECODE",
    "CLAUDE_CODE_SESSION_ID",
    "CODEX_HOME",
    "CODEX_SESSION_ID",
    "CODEX_THREAD_ID",
    "TBHBDEV_RUN_ID",
    "TBHBDEV_RUN_NAME",
    "TBHB_GH_AGENT",
    "TBHB_GH_ROOT_SESSION",
)
FAKE_GH = (
    "import json, os, sys\n"
    "here = os.path.dirname(os.path.abspath(__file__))\n"
    "log = os.path.join(here, 'gh.log')\n"
    "open(log, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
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
    env = {k: v for k, v in os.environ.items() if k not in DROP_VARS}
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


def _run_cli(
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


def _state_file(state: Path, root: str) -> Path:
    return state / f"{hashlib.sha256(root.encode()).hexdigest()}.json"


def _calls(real: Path) -> list[list[str]]:
    log = real / "gh.log"
    return (
        [json.loads(line) for line in log.read_text().splitlines()]
        if log.exists()
        else []
    )


def _payload(
    limit: int = 300,
    limit_origin: str = "default",
    floor: int = 1000,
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
    ok = _run_cli(env, "quota-protocol")
    assert (ok.returncode, ok.stdout, ok.stderr) == (0, "1\n", "")
    bad = _run_cli(env, "quota-protocol", "extra")
    assert bad.returncode == 2
    assert "usage: tbhbdev quota-protocol" in bad.stderr
    assert not state.exists()


@pytest.mark.parametrize(
    "case",
    [
        (
            None,
            (300, "default", 1000, "default"),
            "999",
            "300 (operator default and default)",
            "1000 (operator default and default)",
        ),
        (
            "[gh_budget]\nhourly_limit = 0\n",
            (300, "default", 1000, "default"),
            "5000",
            "0 ({config}: [gh_budget] hourly_limit)",
            "1000 (operator default and default)",
        ),
        (
            "[gh_budget]\nhourly_limit = 30\n",
            (0, "worktree", 1000, "default"),
            "5000",
            "0 (worktree)",
            "1000 (operator default and default)",
        ),
        (
            "[gh_budget]\nhourly_limit = 0\n",
            (40, "TBHBDEV_CONFIG", 900, "TBHBDEV_CONFIG"),
            "5000",
            "0 ({config}: [gh_budget] hourly_limit)",
            "1000 (operator default)",
        ),
        (
            "[gh_budget]\nhourly_limit = 30\ncore_floor = 1200\n",
            (20, "worktree", 1000, "worktree"),
            "1100",
            "20 (worktree)",
            "1200 ({config}: [gh_budget] core_floor)",
        ),
        (
            "[gh_budget]\nhourly_limit = 20\ncore_floor = 1000\n",
            (30, "worktree", 1200, "worktree"),
            "1100",
            "20 ({config}: [gh_budget] hourly_limit)",
            "1200 (worktree)",
        ),
        (
            "[gh_budget]\nhourly_limit = 0\ncore_floor = 1200\n",
            (0, "worktree", 1200, "worktree"),
            "1100",
            "0 ({config}: [gh_budget] hourly_limit and worktree)",
            "1200 ({config}: [gh_budget] core_floor and worktree)",
        ),
    ],
)
def test_reserve_only_enforced_values_and_origins(
    env_root: tuple[dict[str, str], Path, Path, Path, Path],
    case: tuple[str | None, tuple[int, str, int, str], str, str, str],
) -> None:
    env, real, _, _, config = env_root
    op_toml, req, core, want_limit, want_floor = case
    if op_toml is not None:
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(op_toml)
    (real / "core").write_text(core)
    done = _run_cli(
        {**env, "CODEX_THREAD_ID": "t1"},
        "gh-shim",
        "--reserve-only",
        stdin=_payload(*req),
    )
    assert done.returncode == 1
    assert f"hourly_limit={want_limit.format(config=config)}" in done.stderr
    assert f"core_floor={want_floor.format(config=config)}" in done.stderr


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        "{}",
        _payload(limit=-1),
        _payload(limit=True),
        _payload(limit=1, limit_origin=""),
        json.dumps(
            {
                "hourly_limit": 1,
                "hourly_limit_origin": "d",
                "core_floor": "0",
                "core_floor_origin": "d",
            }
        ),
    ],
)
def test_reserve_only_rejects_invalid_payload_before_state_changes(
    env_root: tuple[dict[str, str], Path, Path, Path, Path], raw: str
) -> None:
    env, real, _, state, _ = env_root
    done = _run_cli({**env, "CLAUDECODE": "1"}, "gh-shim", "--reserve-only", stdin=raw)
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
    bad = _run_cli(session, "gh-shim", "--reserve-only", stdin=_payload())
    assert bad.returncode == 1
    assert "must be a whole number" in bad.stderr
    assert not state.exists()

    config.unlink()
    config.mkdir()
    unreadable = _run_cli(session, "gh-shim", "--reserve-only", stdin=_payload())
    assert unreadable.returncode == 1
    assert unreadable.stderr.startswith("gh-shim: refused,")
    assert not state.exists()
    assert _calls(real) == []


def test_reserve_only_succeeds_outside_session_without_state_or_config(
    env_root: tuple[dict[str, str], Path, Path, Path, Path],
) -> None:
    env, real, _, state, config = env_root
    config.parent.mkdir(parents=True, exist_ok=True)
    config.mkdir()
    done = _run_cli(env, "gh-shim", "--reserve-only", stdin=_payload())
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
    res = _run_cli(
        session, "gh-shim", "--reserve-only", stdin=_payload(limit=2, floor=10)
    )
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
    third = _run_cli(
        session, "gh-shim", "--reserve-only", stdin=_payload(limit=2, floor=10)
    )
    assert third.returncode == 1
    assert "budget of 2 per hour" in third.stderr
    assert len(json.loads(_state_file(state, "unknown").read_text())["calls"]) == 2


def test_reserve_only_and_shim_race_for_last_slot(
    env_root: tuple[dict[str, str], Path, Path, Path, Path],
) -> None:
    env, _, shim, state, config = env_root
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("[gh_budget]\nhourly_limit = 1\ncore_floor = 10\n")
    session = {**env, "CODEX_THREAD_ID": "race"}
    p_res = subprocess.Popen(
        [sys.executable, "-m", "tbhbdev", "gh-shim", "--reserve-only"],
        env=session,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    p_shim = subprocess.Popen(
        [str(shim / "gh"), "pr", "view", "1"],
        env=session,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    p_res.communicate(_payload(limit=1, floor=10))
    p_shim.communicate("in")
    assert sorted([p_res.returncode, p_shim.returncode]) == [0, 1]
    assert (
        len(json.loads(_state_file(state, "CODEX_THREAD_ID=race").read_text())["calls"])
        == 1
    )
