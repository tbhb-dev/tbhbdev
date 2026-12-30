"""Check the shell scripts for the shipped CLI."""

import ast
import shlex
from dataclasses import replace

import pytest

from tbhbdev.agent.launch.decisions import bootstrap
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.testing.builders.agent import LINUX

SCAN_DIGEST = "5ca9" * 16


def test_receive_claims_before_extracting() -> None:
    script = bootstrap.receive(
        "run", "sockets", "0" * 64, "3.15", scan_sha256=SCAN_DIGEST
    )
    session_check = 'tmux_state has-session ag-run\ntest "$present" -eq 0 || exit 73'
    owner_input = "IFS= read -r given || exit 73"
    claim = r"""( printf '%s\n' "$given" > "$d/run.owner" ) || exit 73"""
    assert script.index(session_check) < script.index(owner_input)
    assert script.index(owner_input) < script.index("set -C") < script.index(claim)
    assert script.index(claim) < script.index('tar -xf - -C "$d"')
    assert 'for p in "$d/run."*' in script


def test_the_tmux_probe_has_a_hard_timeout_and_exits_75_when_it_expires() -> None:
    script = bootstrap.receive(
        "run", "sockets", "0" * 64, "3.15", scan_sha256=SCAN_DIGEST
    )
    helper = script.split("tmux_state() {\n")[1].split("\n}\n")[0]
    assert 'error=$(bounded tmux -S "$s/agents" -f /dev/null' in helper
    assert 'test "$code" -eq 1 || exit 75' in helper
    bounded = script.split("bounded() {\n")[1].split("\n}\n")[0]
    assert 'timeout 10 "$@"' in bounded
    assert "alarm 10" in bounded
    assert "tmux" not in bounded


def test_receive_checks_digest_before_unpacking_and_installing() -> None:
    digest = "1234" * 16
    python = "/some path/python with 'quotes'"
    script = bootstrap.receive(
        "run", "sockets", digest, python, scan_sha256=SCAN_DIGEST
    )
    steps = [
        'tar -xf - -C "$d"',
        'archive="$d/run.cli.tar"',
        bootstrap.secure_scan("run", SCAN_DIGEST),
        f'test "${{digest%% *}}" = {digest} || exit 65',
        'cli="$d/run.cli"',
        'mkdir "$cli"',
        'mv "$archive" "$cli/bundle.tar"',
        'tar -xf "$cli/bundle.tar" -C "$cli/lib"',
        f'uv venv --python {shlex.quote(python)} "$cli/venv"',
        'uv pip install --python "$cli/venv/bin/python" -r "$cli/lib/requirements.txt"',
    ]
    positions = [script.index(step) for step in steps]
    assert positions == sorted(positions)
    assert 'sha256sum < "$archive"' in script
    assert 'shasum -a 256 < "$archive"' in script
    assert 'rm -f "$archive"' not in script
    assert "trap 'rm -rf \"$cli\"' EXIT" in script
    assert script.endswith("trap - EXIT\n")


def test_receive_writes_isolated_cli_entry_points() -> None:
    script = bootstrap.receive(
        "run", "sockets", "0" * 64, "3.15", scan_sha256=SCAN_DIGEST
    )
    marker = '"$cli/venv/bin/python" -I - "$cli" <<\'PY\'\n'
    entry_points = script.split(marker)[1].split("\nPY\n")[0]
    ast.parse(entry_points)
    assert 'sysconfig.get_path("purelib")' in entry_points
    assert '(site / "tbhbdev-bundle.pth").write_text' in entry_points
    assert "cli / 'lib'" in entry_points
    assert 'shlex.quote(str(cli / "venv/bin/python"))' in entry_points
    assert 'entry = cli / "bin" / "tbhbdev"' in entry_points
    assert '"gh"' not in entry_points
    assert r'#!/bin/sh\nexec {python} -I -m tbhbdev "$@"\n' in entry_points
    assert "entry.chmod(0o700)" in entry_points
    assert 'admin = cli / "venv/bin/tbhb-op-admin"' in entry_points
    assert "from tbhbdev.guard.op.admin import main" in entry_points
    assert "admin.chmod(0o700)" in entry_points


@pytest.mark.parametrize(("steer", "extra"), [(False, ""), (True, " --steer")])
def test_start_dispatches_shipped_program(steer: bool, extra: str) -> None:
    digest = "1234" * 16
    shell, option, script = bootstrap.start(
        "run",
        "sockets",
        LINUX.name,
        (digest, SCAN_DIGEST),
        steer=steer,
    )
    assert (shell, option) == ("/bin/sh", "-c")
    assert 'owner="$d/run.owner"' in script
    assert 'test "$(cat "$owner")" = "$given" || exit 73' in script
    assert "IFS= read -r bundle_seconds || exit 65" in script
    verify = bootstrap.verify("$d/run.cli", digest)
    assert script.index(verify) < script.index("new-session")
    assert script.index(f'test "${{digest%% *}}" = {digest} || exit 65') < script.index(
        "bin/tbhbdev"
    )
    expected = shlex.split(
        "tmux -S '$s/agents' -f /dev/null new-session -d -s ag-run "
        "/usr/bin/env 'TBHBDEV_CLI_BUNDLE_SECONDS=$bundle_seconds' "
        """'${XDG_STATE_HOME:+XDG_STATE_HOME=$state}' """
        "'$d/run.cli/bin/tbhbdev' agent run run --host "
        f"{shlex.quote(LINUX.name)} --owned --cli-sha256 {digest} "
        f"--scan-sha256 {SCAN_DIGEST}{extra}"
    )
    assert shlex.split(script.splitlines()[-1]) == expected


def test_check_slot_uses_shipped_program() -> None:
    digest = "1234" * 16
    config = replace(LINUX, tbhbdev="/unused", max_concurrent_runs=3)
    script = bootstrap.check_slot("run", config, Profile.BUILD, digest)
    assert script.startswith("# tbhbdev-check-slot\n")
    assert script.index(bootstrap.verify("$d/run.cli", digest)) < script.index('exec "')
    assert shlex.split(script.splitlines()[-1]) == [
        "exec",
        "$d/run.cli/bin/tbhbdev",
        "agent",
        "check-slot",
        config.name,
        "build",
        "3",
        "--",
        *config.accounts,
    ]


def test_remove_cli_targets_bundle_directory() -> None:
    script = bootstrap.remove_cli("run")
    assert 'd="$state/tbhbdev/agent-runs"' in script
    assert script.splitlines()[-1] == 'rm -rf "$d/run.cli"'


def test_remove_cli_rejects_invalid_run_name() -> None:
    with pytest.raises(Invalid, match="run name"):
        bootstrap.remove_cli("../run")
