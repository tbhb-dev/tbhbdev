"""Fixtures that fake credentials and launch processes for host-run tests."""

import os
from pathlib import Path

import pytest

from tbhbdev import secrets
from tbhbdev.agent import (
    admission,
    bazel_servers,
    credentials,
    push,
    runfiles,
)
from tbhbdev.agent.run_host import sweep_first
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import (
    constant,
    isolate_host_git,
)
from tbhbdev.testing.builders.credential_values import VALUES
from tbhbdev.testing.fixtures.run_host_fixtures import harness_without_push


@pytest.fixture(params=["regular", "symlinked"])
def fake_host_bin(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    directory = tmp_path / "host-bin"
    directory.mkdir()
    binary = directory / "multicall"
    binary.write_bytes(b"binary")
    binary.chmod(0o755)
    for name in ("true", "env"):
        path = directory / name
        if request.param == "symlinked":
            path.symlink_to(binary.name)
        else:
            path.write_bytes(b"binary")
            path.chmod(0o755)
    return directory


@pytest.fixture
def fake_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_host_bin: Path
) -> None:
    def read(reference: str, **_kwargs: object) -> str:
        return VALUES[reference]

    def installation(*_args: object) -> str:
        return "example-installation-credential"

    operator_home = runfiles.private_dir(tmp_path / "operator-home")
    gitleaks = operator_home / ".local" / "bin" / "gitleaks"
    gitleaks.parent.mkdir(parents=True, exist_ok=True)
    gitleaks.write_bytes(b"binary")
    gitleaks.chmod(0o755)
    monkeypatch.setenv("HOME", str(operator_home))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    for name in ("CACHE", "DATA"):
        monkeypatch.setenv(f"XDG_{name}_HOME", str(tmp_path / name.lower()))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "runtime"))
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    isolate_host_git(tmp_path, monkeypatch)
    monkeypatch.setattr(admission, "ROOT", tmp_path / "admission")
    # A launch must never start a real sweep here; test_sweep_first_io restores it.
    monkeypatch.setattr(sweep_first, "run_sweep", constant(None))
    monkeypatch.setattr(secrets, "read", read)
    monkeypatch.setattr(credentials, "installation_token", installation)

    real_resolve = host_tools.resolve

    def resolve(
        name: str, path: str | None = None, *, follow_symlinks: bool = True
    ) -> str:
        if follow_symlinks and name not in (
            "codex",
            "claude",
            "agy",
            "agy-agent",
            "prek",
        ):
            return real_resolve(name, path)
        if Path(name).is_absolute():
            return str(Path(name).resolve() if follow_symlinks else Path(name))
        return str(fake_host_bin / ("env" if name == "env" else "true"))

    binary = fake_host_bin / "codex"
    binary.write_bytes(b"binary")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_host_bin}:{os.environ['PATH']}")
    monkeypatch.setattr(host_tools, "resolve", resolve)


@pytest.fixture
def host_run(
    monkeypatch: pytest.MonkeyPatch, fake_secrets: None, agent_suffix_case: None
) -> None:
    """Isolate host commands and check portable run-file spelling."""
    del fake_secrets, agent_suffix_case
    monkeypatch.setattr(bazel_servers, "listing", constant(""))
    original_copy = runfiles.copy_final

    def copy(source: Path, destination: Path) -> None:
        assert source.name == "out.final"
        assert destination.name.endswith(".out.final")
        original_copy(source, destination)

    monkeypatch.setattr(runfiles, "copy_final", copy)
    monkeypatch.setattr(push, "run", harness_without_push)
