"""LocalFilesystem, SubprocessRunner, and ProcessHandle seam tests."""

import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import IO, cast

import pytest
from tbhbops_cli.o11y import filesystem
from tbhbops_cli.o11y import render as command
from tbhbops_cli.o11y.runner import ProcessHandle, Result, SubprocessRunner


def test_real_filesystem(tmp_path: Path) -> None:
    fs = filesystem.LocalFilesystem()
    assert fs.root is None
    data = tmp_path.resolve() / "data"
    mask = os.umask(0)
    try:
        fs.mkdir(data)
    finally:
        os.umask(mask)
    assert stat.S_IMODE(data.stat().st_mode) == 0o700
    fs.mkdir(data)
    path = data / "secret"
    fs.write_atomic(path, "test-value\n", 0o400)
    assert fs.read_text(path) == "test-value\n"
    info = fs.lstat(path)
    assert info is not None
    assert stat.S_IMODE(info.st_mode) == 0o400
    fs.chown(path, path.stat().st_uid, path.stat().st_gid)
    fs.chmod(path, 0o600)
    info = fs.lstat(path)
    assert info is not None
    assert stat.S_IMODE(info.st_mode) == 0o600
    assert fs.list_dir(data) == ("secret",)
    fs.write_atomic(path, "replacement", 0o600)
    assert fs.read_text(path) == "replacement"
    fs.write_atomic(path, "raw\r\nnewlines\r", 0o600)
    assert fs.read_text(path) == "raw\r\nnewlines\r"
    assert fs.list_dir(data) == ("secret",)
    fs.unlink(path)
    assert fs.lstat(path) is None


@pytest.mark.parametrize("use_path_flag", [False, True])
@pytest.mark.parametrize("read_directory", [False, True])
def test_parent_open_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    use_path_flag: bool,
    read_directory: bool,
) -> None:
    # A synthetic bit exercises both platform branches even on macOS.
    path_flag = 1 << 29
    if use_path_flag:
        monkeypatch.setattr(os, "O_PATH", path_flag, raising=False)
    else:
        monkeypatch.delattr(os, "O_PATH", raising=False)
    original = os.open
    calls: list[str] = []
    expected = path_flag if use_path_flag and not read_directory else os.O_RDONLY

    def directory_open(name: str, flags: int, mode: int, *, dir_fd: int | None) -> int:
        if sys.platform != "win32":
            if name == ".tmp.child":
                assert flags == os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            else:
                assert flags == expected | os.O_DIRECTORY | os.O_NOFOLLOW
                calls.append(name)
        return original(name, flags & ~path_flag, mode, dir_fd=dir_fd)

    root = tmp_path.resolve()
    (root / "nested").mkdir()
    child = root / "nested/child"
    child.touch()
    fs = filesystem.LocalFilesystem()
    fs.root = root
    monkeypatch.setattr(os, "open", directory_open)
    if read_directory:
        fs.write_atomic(child, "fixture", 0o600)
    else:
        assert fs.lstat(child) is not None
    assert calls == [str(root), "nested"]


@pytest.mark.skipif(
    sys.platform != "linux" or filesystem.effective_uid() == 0,
    reason="Linux O_PATH permission checks require a non-root test user",
)
@pytest.mark.parametrize("mode", [0o311, 0o111])
@pytest.mark.parametrize("trusted_root", [False, True])
def test_lstat_through_search_only_directory(
    tmp_path: Path, mode: int, trusted_root: bool
) -> None:
    fs = filesystem.LocalFilesystem()
    parent = tmp_path.resolve() / "grafana"
    parent.mkdir()
    child = parent / "grafana.db"
    child.write_text("fixture", encoding="utf-8")
    expected = child.stat()
    if trusted_root:
        fs.root = parent
    parent.chmod(mode)
    try:
        assert fs.lstat(child) == expected
        assert fs.lstat(parent / "missing") is None
        assert fs.read_text(child) == "fixture"
        assert fs.read_bytes(child) == b"fixture"
        with pytest.raises(PermissionError):
            fs.list_dir(parent)
        assert stat.S_IMODE(parent.stat().st_mode) == mode
    finally:
        parent.chmod(0o700)


@pytest.mark.parametrize("use_path_flag", [False, True])
def test_lstat_refuses_symlinked_ancestor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, use_path_flag: bool
) -> None:
    if not use_path_flag:
        monkeypatch.delattr(os, "O_PATH", raising=False)
    fs = filesystem.LocalFilesystem()
    root = tmp_path.resolve()
    target = root / "target"
    target.mkdir()
    (target / "child").touch()
    link = root / "link"
    link.symlink_to(target, target_is_directory=True)
    with pytest.raises(OSError, match=r"Not a directory|Too many levels"):
        fs.lstat(link / "child")


def test_real_filesystem_refuses_symlinks_and_files_in_place_of_directories(
    tmp_path: Path,
) -> None:
    fs = filesystem.LocalFilesystem()
    data = tmp_path.resolve() / "links"
    fs.mkdir(data)
    path = data / "secret"
    target = data / "target"
    target.write_text("untouched", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        fs.mkdir(target)
    (data / ".tmp.secret").symlink_to(target)
    with pytest.raises(FileExistsError):
        fs.write_atomic(path, "unsafe", 0o600)
    assert target.read_text(encoding="utf-8") == "untouched"
    (data / "link").symlink_to(data, target_is_directory=True)
    with pytest.raises(OSError, match=r"Not a directory|Too many levels"):
        fs.read_text(data / "link/target")
    info = fs.lstat(data / "link")
    assert info is not None
    assert stat.S_ISLNK(info.st_mode)
    dangling = data / "dangling"
    dangling.symlink_to(data / "missing")
    with pytest.raises(OSError, match="Too many levels"):
        fs.chown(dangling, path.parent.stat().st_uid, path.parent.stat().st_gid)
    link = data / "file-link"
    link.symlink_to(target)
    fs.chmod(target, 0o600)
    with pytest.raises(OSError, match="Too many levels"):
        fs.chmod(link, 0o400)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_effective_uid() -> None:
    assert filesystem.effective_uid() == os.geteuid()


@pytest.mark.parametrize("operation", ["write", "fchmod", "fsync", "rename"])
def test_atomic_failure_removes_temporary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    fs = filesystem.LocalFilesystem()
    path = tmp_path.resolve() / "secret"

    def fail(*_args: object, **_kwargs: object) -> None:
        msg = "injected failure"
        raise OSError(msg)

    if operation == "write":
        original = os.fdopen

        def broken_stream(fd: int, mode: str) -> IO[str]:
            stream = original(fd, mode)
            monkeypatch.setattr(stream, "write", fail)
            return stream

        monkeypatch.setattr(os, "fdopen", broken_stream)
    else:
        monkeypatch.setattr(os, operation, fail)
    with pytest.raises(OSError, match="injected failure"):
        fs.write_atomic(path, "test-value", 0o600)
    assert list(tmp_path.iterdir()) == []


def test_mkdir_does_not_create_ancestors(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        filesystem.LocalFilesystem().mkdir(tmp_path.resolve() / "missing/child")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("kind", ["file", "fifo"])
def test_ancestor_must_be_directory(
    tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    ancestor = tmp_path.resolve() / "ancestor"
    if kind == "fifo":
        if sys.platform != "win32":
            os.mkfifo(ancestor)
    else:
        ancestor.touch()
    original = os.open

    def directory_open(name: str, flags: int, mode: int, *, dir_fd: int | None) -> int:
        if sys.platform != "win32":
            assert flags & os.O_DIRECTORY
        return original(name, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", directory_open)
    with pytest.raises(NotADirectoryError):
        filesystem.LocalFilesystem().lstat(ancestor / "child")


def test_atomic_cleanup_failure_preserves_write_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = os.fdopen
    failure = ValueError("original write failure")
    unlinks = []

    def fail_write(_text: str) -> int:
        raise failure

    def broken_stream(fd: int, mode: str) -> IO[str]:
        stream = original(fd, mode)
        monkeypatch.setattr(stream, "write", fail_write)
        return stream

    def fail_unlink(name: str, *, dir_fd: int) -> None:
        unlinks.append((name, dir_fd))
        message = "cleanup failure"
        raise OSError(message)

    monkeypatch.setattr(os, "fdopen", broken_stream)
    monkeypatch.setattr(os, "unlink", fail_unlink)
    with pytest.raises(ValueError, match="original write failure") as exc:
        filesystem.LocalFilesystem().write_atomic(
            tmp_path.resolve() / "secret", "test-value", 0o600
        )
    assert exc.value is failure
    assert len(unlinks) == 1
    assert unlinks[0][0] == ".tmp.secret"
    assert unlinks[0][1] >= 0


@pytest.mark.parametrize("input_data", [None, "fixture\nwith unicode: \u2603"])
def test_subprocess_runner(
    monkeypatch: pytest.MonkeyPatch, input_data: str | None
) -> None:
    calls = []

    def fake(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 3, "out", "err")

    monkeypatch.setattr(subprocess, "run", fake)
    assert SubprocessRunner().run(
        ["docker", "version"], {"PATH": "/bin"}, 900, input_data=input_data
    ) == Result(3, "out", "err")
    assert calls == [
        (
            ["docker", "version"],
            {
                "env": {"PATH": "/bin"},
                "timeout": 900,
                "input": input_data,
                "capture_output": True,
                "text": True,
                "encoding": "utf-8",
                "errors": "surrogateescape",
                "check": False,
            },
        )
    ]

    def timeout(*_args: object, **_kwargs: object) -> None:
        msg = "docker"
        raise subprocess.TimeoutExpired(msg, 1)

    monkeypatch.setattr(subprocess, "run", timeout)
    assert SubprocessRunner().run([], {}, 1) == Result(None)

    def missing(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", missing)
    assert SubprocessRunner().run([], {}, 1) == Result(127)


def test_temporary_directory_seam(monkeypatch: pytest.MonkeyPatch) -> None:

    calls = []

    def make(**kwargs: object) -> str:
        calls.append(kwargs)
        return "/temporary"

    monkeypatch.setattr(tempfile, "mkdtemp", make)
    assert filesystem.LocalFilesystem().temporary_directory() == Path("/temporary")
    assert calls == [{"prefix": "o11y-validate-"}]


def test_temporary_directory_resolves_ancestors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path.resolve()
    target = root / "target"
    target.mkdir()
    link = root / "link"
    link.symlink_to(target, target_is_directory=True)
    monkeypatch.setattr(tempfile, "tempdir", str(link))
    fs = filesystem.LocalFilesystem()
    temporary = fs.temporary_directory()
    assert temporary.parent == target
    assert temporary == temporary.resolve()
    assert all(not part.is_symlink() for part in (temporary, *temporary.parents))
    command.remove_tree(fs, temporary)
    assert not temporary.exists()
    assert list(target.iterdir()) == []


def test_effective_gid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "getegid", lambda: 456)
    assert filesystem.effective_gid() == 456


def test_process_handle_kill(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[object] = []

    class Process:
        pid = 123

    def killpg(pid: int, sig: int) -> None:
        calls.append(("killpg", pid, sig))

    monkeypatch.setattr(os, "killpg", killpg)
    handle = ProcessHandle(cast("subprocess.Popen[bytes]", Process()))
    handle.kill()
    assert calls == [("killpg", 123, 9)]

    def vanished(_pid: int, _sig: int) -> None:
        raise ProcessLookupError

    monkeypatch.setattr(os, "killpg", vanished)
    handle.kill()
