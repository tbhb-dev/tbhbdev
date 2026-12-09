"""The argv builders use literal values and an isolated session-key path."""

import os
from unittest.mock import patch
lazy from pathlib import Path

import pytest

from tbhbdev.support import ssh
from tbhbdev.support.model import Invalid
from tbhbdev.testing.builders.agent_driver_example import write_standalone_fake
from tbhbdev.testing.builders.agent_example import trusted_executables

pytestmark = pytest.mark.usefixtures("isolated_home")  # noqa: V107


@pytest.fixture(autouse=True)
def fixed_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    trusted_executables(monkeypatch)


@pytest.mark.parametrize("hostname", ["example-local", "example-local.example.com"])
@pytest.mark.parametrize("key_kind", ["missing", "file", "directory"])
def test_ssh(isolated_home: Path, hostname: str, key_kind: str) -> None:
    key = isolated_home / ".ssh" / "sessions" / "example-local_ed25519"
    key.parent.mkdir(parents=True)
    # Another machine's key must never be selected as a fallback.
    (key.parent / "example-other_ed25519").touch()
    if key_kind == "file":
        key.touch()
    elif key_kind == "directory":
        key.mkdir()
    with patch("socket.gethostname", return_value=hostname):
        result = ssh.ssh_argv(
            "example-linux",
            ("example-tool", "run", "a b"),
            account="agent",
            login_shell="bash",
        )
    identity = (
        ("-i", str(key), "-o", "IdentityAgent=none", "-o", "IdentitiesOnly=yes")
        if key_kind == "file"
        else ()
    )
    options = (
        "BatchMode=yes",
        "ConnectTimeout=15",
        "ServerAliveInterval=30",
        "ServerAliveCountMax=3",
    )
    assert result == (
        "/usr/bin/ssh",
        *(part for option in options for part in ("-o", option)),
        *identity,
        "-l",
        "agent",
        "example-linux",
        "/bin/bash -c 'example-tool run '\"'\"'a b'\"'\"''",
    )


def test_ssh_uses_the_hosts_shell() -> None:
    result = ssh.ssh_argv(
        "example-macos", ("true",), account="agent", login_shell="zsh"
    )
    assert result[-2:] == ("example-macos", "/bin/zsh -c true")


@pytest.mark.parametrize("account", ["agent", "ops"])
def test_ssh_account(account: str) -> None:
    result = ssh.ssh_argv(
        "example-linux", ("true",), account=account, login_shell="bash"
    )
    assert result[-4:] == ("-l", account, "example-linux", "/bin/bash -c true")


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_executables_resolve_only_fixed_path(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    name = "ssh"
    monkeypatch.setattr(ssh.sys, "platform", platform)
    expected = "/usr/bin:/bin:/usr/sbin:/sbin"
    if platform == "darwin":
        expected += ":/opt/homebrew/bin:/usr/local/bin"

    def which(program: str, *, path: str) -> str:
        assert program == name
        assert path == expected
        return "/usr/bin/" + name

    monkeypatch.setattr(ssh.shutil, "which", which)
    assert ssh.executable("ssh") == "/usr/bin/" + name

    def missing(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(ssh.shutil, "which", missing)
    with pytest.raises(
        Invalid, match=f"required executable '{name}' missing from fixed PATH"
    ):
        ssh.executable("ssh")


def test_timeout_reaps_only_its_ssh_child(
    tmp_path: Path,
) -> None:
    program = tmp_path / "ssh"
    pid_file = tmp_path / "pid"
    write_standalone_fake(
        program,
        (
            "import os\nimport time\nfrom pathlib import Path\n"
            f"Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
            "time.sleep(2)\n"
        ),
    )

    with pytest.raises(ssh.TransportError, match="transport failed"):
        ssh.run_args("example-linux", (str(program),), timeout=0.5)
    pid = int(pid_file.read_text())
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)
