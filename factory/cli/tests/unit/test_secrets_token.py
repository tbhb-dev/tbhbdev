"""Tests for the Connect token in tbhbdev.secrets, from the keychain or a file.

The macOS keychain tests run a stub security executable with HOME in
tmp_path (see conftest.py); the Linux token file tests use a real file under a
test home.
"""

import json
import os
import stat
import subprocess
import traceback
from typing import TYPE_CHECKING
lazy from pathlib import Path

import pytest

from tbhbdev import secrets
from tbhbdev.testing.fixtures.stub_fixtures import stubs as stubs  # noqa: PLC0414

if TYPE_CHECKING:
    from tbhbdev.testing.fixtures.stub_fixtures import Stubs

# The token in the keychain.


def test_token_override_skips_the_keychain(
    stubs: Stubs, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(secrets.TEST_TOKEN_ENV, "fake-override")
    assert secrets.token() == "fake-override"
    assert stubs.calls() == []


def mac_keychain(stubs: Stubs, home: Path, value: str | None) -> None:
    """A macOS agent keychain under HOME, holding VALUE when it isn't None."""
    path = home / "Library" / "Keychains" / f"{secrets.KEYCHAIN}-db"
    path.parent.mkdir(parents=True)
    items: dict[str, str] = {}
    if value is not None:
        items[f"{secrets.SERVICE}/{secrets.ACCOUNT}"] = value
    path.write_text(json.dumps({"password": "", "locked": True, "items": items}))
    assert stubs.calls() == []


def test_token_on_macos_unlocks_then_reads_the_agent_keychain(
    stubs: Stubs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(secrets.platform, "system", lambda: "Darwin")
    mac_keychain(stubs, tmp_path / "home", "fake-mac-token")
    assert secrets.token() == "fake-mac-token"
    assert stubs.argvs("security") == [
        ["unlock-keychain", "-p", "", secrets.KEYCHAIN],
        [
            "find-generic-password",
            "-s",
            secrets.SERVICE,
            "-a",
            secrets.ACCOUNT,
            "-w",
            secrets.KEYCHAIN,
        ],
    ]


@pytest.mark.parametrize("make", [True, False])
def test_token_on_macos_without_an_entry_fails(
    stubs: Stubs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    make: bool,
) -> None:
    monkeypatch.setattr(secrets.platform, "system", lambda: "Darwin")
    if make:
        mac_keychain(stubs, tmp_path / "home", None)
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.token()
    assert str(caught.value) == (
        "no Connect token in this user's keychain. "
        "Use the operator's host tooling to install it."
    )
    # Not even security's own complaint about a missing keychain.
    assert capfd.readouterr() == ("", "")


@pytest.mark.parametrize("value", ["fake-token ", "fake-tokenX"])
def test_token_strips_only_the_newline_security_adds(
    stubs: Stubs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setattr(secrets.platform, "system", lambda: "Darwin")
    mac_keychain(stubs, tmp_path / "home", value)
    assert secrets.token() == value


HINT = "have configuration management install it"


@pytest.fixture
def linux_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home for a Linux user, with a private secrets directory."""
    monkeypatch.setattr(secrets.platform, "system", lambda: "Linux")
    monkeypatch.delenv(secrets.TEST_TOKEN_ENV, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    (tmp_path / ".config" / "tbhbdev" / "secrets").mkdir(parents=True)
    (tmp_path / ".config" / "tbhbdev" / "secrets").chmod(0o700)
    return tmp_path


def token_file(home: Path, text: str | None = "fake-linux-token\n") -> Path:
    path = home / ".config" / "tbhbdev" / "secrets" / "connect-token"
    if text is not None:
        path.write_text(text)
        path.chmod(0o600)
    return path


def test_the_linux_token_path_is_under_home() -> None:
    assert (
        secrets.LINUX_TOKEN_FILE.as_posix() == ".config/tbhbdev/secrets/connect-token"
    )


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("fake-linux-token\n", "fake-linux-token"),
        ("fake-linux-token", "fake-linux-token"),
        ("fake-linux-token\n\n", "fake-linux-token"),
        ("fake-linux-token ", "fake-linux-token"),
        (" \t\r\nfake-linux-token \r\n", "fake-linux-token"),
    ],
)
def test_token_on_linux_reads_the_file(linux_home: Path, text: str, value: str) -> None:
    token_file(linux_home, text)
    assert secrets.token() == value


def test_token_on_linux_ignores_xdg_config_home(linux_home: Path) -> None:
    token_file(linux_home)
    other = linux_home / "xdg" / "tbhbdev" / "secrets"
    other.mkdir(parents=True)
    (other / "connect-token").write_text("wrong")
    assert secrets.token() == "fake-linux-token"


def refused(path: Path, problem: str) -> str:
    return f"the Connect token file {path} {problem}; {HINT}"


def test_token_on_linux_without_a_file_fails(linux_home: Path) -> None:
    path = token_file(linux_home, None)
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.token()
    assert str(caught.value) == refused(
        path, "can't be opened: No such file or directory"
    )


def test_token_on_linux_without_a_directory_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(secrets.platform, "system", lambda: "Linux")
    monkeypatch.delenv(secrets.TEST_TOKEN_ENV, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(secrets.SecretsError, match="can't be opened"):
        secrets.token()


@pytest.mark.parametrize("text", ["", "\n", " \t\r\n"])
def test_token_on_linux_with_an_empty_file_fails(linux_home: Path, text: str) -> None:
    path = token_file(linux_home, text)
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.token()
    assert str(caught.value) == refused(path, "is empty")


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o660, 0o602, 0o610, 0o601])
def test_token_on_linux_refuses_a_file_open_to_others(
    linux_home: Path, mode: int
) -> None:
    path = token_file(linux_home)
    path.chmod(mode)
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.token()
    assert str(caught.value) == refused(path, "is accessible to its group or others")
    assert "fake-linux-token" not in str(caught.value)


@pytest.mark.parametrize("mode", [0o750, 0o705, 0o770, 0o701, 0o710, 0o702])
def test_token_on_linux_refuses_a_directory_open_to_others(
    linux_home: Path, mode: int
) -> None:
    path = token_file(linux_home)
    path.parent.chmod(mode)
    try:
        with pytest.raises(secrets.SecretsError) as caught:
            secrets.token()
    finally:
        path.parent.chmod(0o700)
    assert str(caught.value) == (
        f"the Connect token directory {path.parent} is unsafe; {HINT}"
    )


def test_token_on_linux_refuses_a_symlink(linux_home: Path) -> None:
    path = token_file(linux_home, None)
    real = linux_home / "real-token"
    real.write_text("fake-linux-token\n")
    real.chmod(0o600)
    path.symlink_to(real)
    with pytest.raises(secrets.SecretsError, match="can't be opened") as caught:
        secrets.token()
    assert "fake-linux-token" not in str(caught.value)


def test_token_on_linux_refuses_a_symlinked_directory(linux_home: Path) -> None:
    path = token_file(linux_home)
    moved = linux_home / "moved"
    path.parent.rename(moved)
    path.parent.symlink_to(moved)
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.token()
    assert "can't be opened" in str(caught.value)


def test_token_on_linux_refuses_a_file_that_is_not_regular(linux_home: Path) -> None:
    path = token_file(linux_home, None)
    path.mkdir()
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.token()
    assert str(caught.value) == refused(path, "isn't a regular file")


def test_token_on_linux_refuses_a_file_another_user_owns(
    linux_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = token_file(linux_home)
    real_stat = os.fstat

    def fstat(fd: int) -> os.stat_result:
        found = real_stat(fd)
        values = list(found)
        if stat.S_ISREG(found.st_mode):
            values[4] += 1
        return os.stat_result(values)

    monkeypatch.setattr(secrets.os, "fstat", fstat)
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.token()
    assert str(caught.value) == refused(path, "isn't owned by this user")


def test_token_on_linux_refuses_a_directory_another_user_owns(
    linux_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = token_file(linux_home)
    me = os.geteuid()
    real_stat = os.fstat

    def fstat(fd: int) -> os.stat_result:
        found = real_stat(fd)
        if stat.S_ISDIR(found.st_mode):
            values = list(found)
            values[4] = me + 1
            return os.stat_result(values)
        return found

    monkeypatch.setattr(secrets.os, "fstat", fstat)
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.token()
    assert str(caught.value) == (
        f"the Connect token directory {path.parent} is unsafe; {HINT}"
    )


def test_token_on_linux_refuses_a_fifo(linux_home: Path) -> None:
    path = token_file(linux_home, None)
    os.mkfifo(path, 0o600)
    with pytest.raises(secrets.SecretsError, match="isn't a regular file"):
        secrets.token()


def test_token_without_the_keychain_tool_fails(
    stubs: Stubs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(secrets.platform, "system", lambda: "Darwin")
    (tmp_path / "empty").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.token()
    assert str(caught.value) == (
        "can't read the Connect token: security isn't installed"
    )
    assert stubs.calls() == []


@pytest.fixture
def resolved_security(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("HOME", str(tmp_path))
    executable = str(tmp_path / "host-bin" / "security")

    def which(name: str, **_kwargs: object) -> str | None:
        return executable if name == "security" else None

    monkeypatch.setattr(secrets.shutil, "which", which)
    return executable


def test_token_uses_explicit_resolver(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(secrets.platform, "system", lambda: "Darwin")
    monkeypatch.delenv(secrets.TEST_TOKEN_ENV, raising=False)
    seen: list[str] = []

    def resolve(name: str) -> str:
        seen.append(name)
        return str(tmp_path / "custom-security")

    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert argv[0] == str(tmp_path / "custom-security")
        return subprocess.CompletedProcess(argv, 0, b"resolved-token\n", b"")

    monkeypatch.setattr("tbhbdev.support.process.subprocess.run", run)
    assert secrets.token(resolve=resolve) == "resolved-token"
    assert seen == ["security"]


@pytest.mark.parametrize("command", ["unlock-keychain", "find-generic-password"])
def test_keychain_timeout(
    monkeypatch: pytest.MonkeyPatch, command: str, resolved_security: str
) -> None:
    monkeypatch.setattr(secrets.platform, "system", lambda: "Darwin")
    monkeypatch.delenv(secrets.TEST_TOKEN_ENV, raising=False)
    commands: list[str] = []

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert argv[0] == resolved_security
        assert kwargs["timeout"] == secrets.KEYCHAIN_TIMEOUT == 10.0
        commands.append(argv[1])
        if argv[1] == command:
            raise subprocess.TimeoutExpired(
                argv,
                secrets.KEYCHAIN_TIMEOUT,
                output=b"stdout-marker",
                stderr=b"stderr-marker",
            )
        return subprocess.CompletedProcess(argv, 0, b"fake-token\n", b"")

    monkeypatch.setattr("tbhbdev.support.process.subprocess.run", run)
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.token()
    assert str(caught.value) == "the keychain read timed out after 10.0 seconds"
    assert commands[-1] == command
    message = "".join(traceback.format_exception(caught.value))
    assert "stdout-marker" not in message
    assert "stderr-marker" not in message


def test_keychain_missing_executable(
    monkeypatch: pytest.MonkeyPatch, resolved_security: str
) -> None:
    monkeypatch.setattr(secrets.platform, "system", lambda: "Darwin")
    monkeypatch.delenv(secrets.TEST_TOKEN_ENV, raising=False)

    def missing(
        argv: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        assert argv[0] == resolved_security
        raise FileNotFoundError

    monkeypatch.setattr("tbhbdev.support.process.subprocess.run", missing)
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.token()
    assert str(caught.value) == (
        "can't read the Connect token: security isn't installed"
    )


def fake_runs(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Every command token runs, each printing a fake token and succeeding."""
    commands: list[list[str]] = []

    def run(argv: list[str], **_: bool) -> subprocess.CompletedProcess[bytes]:
        commands.append(argv)
        return subprocess.CompletedProcess(argv, 0, b"fake-token\n", b"")

    monkeypatch.setattr("tbhbdev.support.process.subprocess.run", run)
    monkeypatch.delenv(secrets.TEST_TOKEN_ENV, raising=False)
    return commands


# macOS finds a stub tool whatever the case of its name, so these check the
# names token runs without the stubs.


def test_token_on_macos_uses_resolved_security(
    monkeypatch: pytest.MonkeyPatch, resolved_security: str
) -> None:
    monkeypatch.setattr(secrets.platform, "system", lambda: "Darwin")
    commands = fake_runs(monkeypatch)
    assert secrets.token() == "fake-token"
    assert [argv[:2] for argv in commands] == [
        [resolved_security, "unlock-keychain"],
        [resolved_security, "find-generic-password"],
    ]


@pytest.mark.parametrize(("returncode", "stdout"), [(0, b""), (1, b"fake-token\n")])
def test_macos_rejects_empty_or_failed_keychain_reads(
    monkeypatch: pytest.MonkeyPatch,
    returncode: int,
    stdout: bytes,
    resolved_security: str,
) -> None:
    monkeypatch.setattr(secrets.platform, "system", lambda: "Darwin")

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        assert argv[0] == resolved_security
        return subprocess.CompletedProcess(argv, returncode, stdout, b"")

    monkeypatch.setattr("tbhbdev.support.process.subprocess.run", run)
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.token()
    assert str(caught.value) == (
        "no Connect token in this user's keychain. "
        "Use the operator's host tooling to install it."
    )


def test_linux_replaces_invalid_utf8(linux_home: Path) -> None:
    path = token_file(linux_home)
    path.write_bytes(b"fake-\xff-token\n")
    assert secrets.token() == "fake-\ufffd-token"


@pytest.mark.parametrize("fail", ["directory", "file", "read", "none"])
def test_linux_token_descriptors_are_checked_and_closed(
    linux_home: Path, monkeypatch: pytest.MonkeyPatch, fail: str
) -> None:
    path = token_file(linux_home)
    real_open, real_fstat, real_read = os.open, os.fstat, os.read
    opened: list[int] = []
    failed = False

    def open_checked(name: str | Path, flags: int, **kwargs: int) -> int:
        if not opened:
            assert name == path.parent
            assert flags == os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
            assert kwargs == {}
        else:
            assert name == "connect-token"
            assert flags == os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
            assert kwargs == {"dir_fd": opened[0]}
            moved = linux_home / "moved"
            path.parent.rename(moved)
            path.parent.mkdir()
            token_file(linux_home, "replacement")
        fd = real_open(name, flags, **kwargs)
        opened.append(fd)
        return fd

    def fstat_checked(fd: int) -> os.stat_result:
        nonlocal failed
        if (
            fd in opened
            and not failed
            and fail == ("directory" if fd == opened[0] else "file")
        ):
            failed = True
            message = "stat failed"
            raise OSError(message)
        return real_fstat(fd)

    def read_checked(fd: int, count: int) -> bytes:
        assert count == secrets.MAX_TOKEN_FILE + 1
        if fail == "read":
            message = "read failed"
            raise OSError(message)
        return real_read(fd, count)

    monkeypatch.setattr(secrets.os, "open", open_checked)
    monkeypatch.setattr(secrets.os, "fstat", fstat_checked)
    monkeypatch.setattr(secrets.os, "read", read_checked)
    if fail == "none":
        assert secrets.token() == "fake-linux-token"
    else:
        with pytest.raises(secrets.SecretsError, match="can't be opened"):
            secrets.token()
    for fd in opened:
        with pytest.raises(OSError, match="Bad file descriptor"):
            real_fstat(fd)


@pytest.mark.parametrize(
    "size",
    [secrets.MAX_TOKEN_FILE - 1, secrets.MAX_TOKEN_FILE, secrets.MAX_TOKEN_FILE + 1],
)
def test_linux_token_size_limit(linux_home: Path, size: int) -> None:
    path = token_file(linux_home, "x" * size)
    if size > secrets.MAX_TOKEN_FILE:
        with pytest.raises(secrets.SecretsError) as caught:
            secrets.token()
        assert str(caught.value) == refused(
            path, f"exceeds {secrets.MAX_TOKEN_FILE} bytes"
        )
    else:
        assert secrets.token() == "x" * size
