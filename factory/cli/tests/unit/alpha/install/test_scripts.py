"""Tests for rendering Git hook and shell scripts."""

from pathlib import Path, PurePath

from tbhbdev.alpha.install.scripts import (
    SHIM_MARK,
    identity_shim,
    path_export,
    pre_push_shim,
)


def test_pre_push_shim_default_text() -> None:
    expected = """#!/example/python3
# tbhbdev alpha agent identity hook (tbhbdev alpha install)
import os
import pathlib
import re
import shutil
import subprocess
import sys

payload = sys.stdin.buffer.read()
run_env = {}
status = 0
if shutil.which("tbhbdev"):
    status = subprocess.run(
        ["tbhbdev", "alpha", "pre-push-guard", *sys.argv[1:]],
        input=payload, env=os.environ | run_env, check=False,
    ).returncode
else:
    target = sys.argv[2].strip() if len(sys.argv) > 2 else ""
    if not target:
        print("pre-push: cannot determine the push destination", file=sys.stderr)
    org_target = re.fullmatch('example', target, re.IGNORECASE | re.ASCII)
    if not target or run_env or org_target:
        print("pre-push: tbhbdev is not on PATH; push refused", file=sys.stderr)
        print(
            "pre-push: install tbhbdev on PATH and run "
            "tbhbdev alpha install",
            file=sys.stderr,
        )
        status = 1
next_hook = pathlib.Path(__file__).with_name("pre-push.prek")
if next_hook.is_file():
    result = subprocess.run([str(next_hook), *sys.argv[1:]], input=payload, check=False)
    status = status or result.returncode
sys.exit(status)
"""
    assert pre_push_shim(PurePath("/example/python3"), "example", {}) == expected


def test_pre_push_shim_prefers_the_given_program(tmp_path: Path) -> None:
    program = str(tmp_path / "bundle with spaces/bin/tbhbdev")
    script = pre_push_shim(PurePath("/example/python3"), "example", {}, program=program)
    assert f"program = {program!r}\n" in script
    assert 'os.access(program, os.X_OK) else shutil.which("tbhbdev")' in script
    assert '[program, "alpha", "pre-push-guard", *sys.argv[1:]]' in script
    assert "if not target or run_env or org_target:" in script
    assert "pre-push: tbhbdev is not on PATH; push refused" in script


def test_identity_shim_substitutes_the_hook_and_agent_values() -> None:
    script = identity_shim(
        "commit-msg", "check", "example", ("SESSION",), "agent@example.test"
    )
    assert script.startswith(f"#!/bin/sh\n{SHIM_MARK}\n")
    assert 'tbhbdev alpha identity check "$@"' in script
    assert "${SESSION:-}" in script
    assert "'agent@example.test'" in script
    assert "grep -Eqi '^example$'" in script
    assert "/commit-msg.prek" in script


def test_path_export_preserves_existing_lines_and_is_idempotent() -> None:
    directory = PurePath("/path with spaces")
    line = """export PATH='/path with spaces'":$PATH"\n"""
    assert path_export(directory, "") == line
    assert path_export(directory, "export A=1\n") == line
    assert path_export(directory, "export A=1") == "\n" + line
    assert path_export(directory, f"export A=1\n{line}") == ""
