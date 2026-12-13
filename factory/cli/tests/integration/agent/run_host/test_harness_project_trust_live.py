"""Opt-in check of the Codex project configuration trust override."""

import dataclasses
import os
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import credentials, runfiles
from tbhbdev.agent.model import Harness
from tbhbdev.agent.run_host.auth import finish_auth
from tbhbdev.agent.run_host.harness import harness_command
from tbhbdev.agent.run_host.paths import planned_paths
from tbhbdev.agent.run_host.preflight import resolve_harness
from tbhbdev.agent.run_host.state import Prepared
from tbhbdev.testing.builders.agent_host_example import make_run

if TYPE_CHECKING:
    from collections.abc import Generator

    from tbhbdev.agent.model import RunPaths
    from tbhbdev.agent.run_host.state import Run


@contextmanager
def _codex_auth(
    run: Run, paths: RunPaths, account_home: Path, root: Path
) -> Generator[RunPaths]:
    assert run.request.harness is Harness.CODEX
    directory = Path(paths.codex_home)
    assert directory.resolve().is_relative_to(root.resolve())
    runfiles.private_dir(directory)
    before = None
    try:
        before = credentials.auth_copy(
            account_home / ".codex" / "auth.json", directory / "auth.json"
        )
        yield paths
    finally:
        prepared = Prepared(
            paths,
            credentials.Delivery({}, None, claude_profile=None),
            before,
        )
        reason = finish_auth(dataclasses.replace(run, home=account_home), prepared)
        assert reason is None, reason
        assert not list(root.rglob("auth.json"))


live_only = pytest.mark.skipif(
    os.environ.get("TBHBDEV_CODEX_TRUST_LIVE") != "1",
    reason="set TBHBDEV_CODEX_TRUST_LIVE=1 to run the Codex project trust probe",
)


@live_only
def test_codex_exec_refuses_project_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    installed = shutil.which("codex")
    if installed is None:
        pytest.fail("codex: harness binary not installed")
    run = make_run(tmp_path)
    paths = planned_paths(run)
    workspace = Path(paths.worktree)
    workspace.mkdir(parents=True)
    subprocess.run(
        ["git", "init", "--template=", str(workspace)], check=True, capture_output=True
    )
    project = workspace / ".codex"
    project.mkdir()
    (project / "config.toml").write_text("invalid = [")
    run.files.write("prompt", "probe")
    value, executable = resolve_harness(run, paths)
    prepared = Prepared(paths, credentials.Delivery({}, None, None), None)
    command = harness_command(run, prepared, value, executable)
    command = (
        *command[:-1],
        "-c",
        'model_provider="example-nonexistent-provider"',
        command[-1],
    )
    scratch_home = tmp_path / "scratch-home"
    scratch_home.mkdir()
    environment = value.env | {
        "HOME": str(scratch_home),
        "CODEX_HOME": paths.codex_home,
    }
    with _codex_auth(run, paths, run.home, tmp_path):
        untrusted = subprocess.run(
            command,
            input="probe",
            cwd=workspace,
            env=environment,
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
        )
        assert "example-nonexistent-provider" in untrusted.stderr
        assert "model provider" in untrusted.stderr.lower()
        assert "not found" in untrusted.stderr.lower()
        assert "toml parse error" not in untrusted.stderr.lower()
        trusted_command = tuple(
            arg.replace('trust_level="untrusted"', 'trust_level="trusted"')
            for arg in command
        )
        trusted = subprocess.run(
            trusted_command,
            input="probe",
            cwd=workspace,
            env=environment,
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
        )
        assert trusted.returncode != 0
        assert "toml parse error" in trusted.stderr.lower()
        assert str(project / "config.toml") in trusted.stderr
        assert "example-nonexistent-provider" not in trusted.stderr
