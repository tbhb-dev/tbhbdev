"""Private atomic records and writers waiting on the index's stable lock."""

import errno
import fcntl
import json
import os
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import runfiles
from tbhbdev.agent.decisions import request
from tbhbdev.agent.model import Invalid
from tbhbdev.agent.run_host.index import IndexRun, index_entry
from tbhbdev.support import files as support_files
from tbhbdev.support import locks
from tbhbdev.testing.builders.agent_host_example import bounded_file_reads
from tbhbdev.testing.builders.run_request import BUILD
from tbhbdev.testing.files import read_jsonl

if TYPE_CHECKING:
    from collections.abc import Generator


def test_private_request_and_snapshot(tmp_path: Path) -> None:
    files = runfiles.RunFiles(tmp_path / "runs", "run-1")
    assert files.uncertain is False
    assert files.name == "run-1"
    assert files.root == tmp_path / "runs"
    assert files.root.stat().st_mode & 0o777 == 0o700
    files.receive(request.parse(BUILD))
    assert "run-1.request.json" in {p.name for p in files.root.iterdir()}
    assert json.loads(files.path("request.json").read_text()) == BUILD
    assert files.path("request.json").stat().st_mode & 0o777 == 0o600
    for suffix, text in (("phase", "running"), ("launched", ""), ("rc", "0\n")):
        files.write(suffix, text)
    files.root.chmod(0o755)
    assert runfiles.private_dir(files.root).stat().st_mode & 0o777 == 0o700


def test_host_log_appends_without_replacing_prior_output(tmp_path: Path) -> None:
    files = runfiles.RunFiles(tmp_path, "example")
    previous = os.umask(0o077)
    try:
        files.write("log", "harness output\n")
    finally:
        os.umask(previous)
    inode = files.path("log").stat().st_ino
    files.write("log", "host cleanup\n")
    assert files.path("log").stat().st_ino == inode
    assert files.path("log").read_text() == "harness output\nhost cleanup\n"
    assert files.path("log").stat().st_mode & 0o777 == 0o640


def test_acl_run_directory_keeps_its_mask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "runs"
    assert runfiles.has_run_log_acl(root) is False
    root.mkdir(mode=0o700)
    assert runfiles.has_run_log_acl(root) is False
    root.chmod(0o750)

    def missing(_name: str) -> None:
        return None

    def found(name: str) -> str:
        return name

    monkeypatch.setattr(runfiles.shutil, "which", missing)
    assert runfiles.has_run_log_acl(root) is False
    monkeypatch.setattr(runfiles.shutil, "which", found)
    for code, out, expected in (
        (0, "user::rwx\n", False),
        (1, runfiles.runfiles_names.ALLOY_ACCESS_ACL, False),
        (0, runfiles.runfiles_names.ALLOY_ACCESS_ACL + "\n", True),
    ):

        def getfacl(
            _argv: list[str],
            code: int = code,
            out: str = out,
            **_options: object,
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess([], code, out)

        monkeypatch.setattr(runfiles.subprocess, "run", getfacl)
        assert runfiles.has_run_log_acl(root) is expected
    assert runfiles.RunFiles(root, "run-1").root == root
    assert root.stat().st_mode & 0o777 == 0o750


def test_log_open_failure_closes_the_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[int] = []
    real_open = os.open

    def record(path: str, flags: int, mode: int) -> int:
        opened.append(real_open(path, flags, mode))
        return opened[-1]

    def refuse(_fd: int, _mode: int) -> None:
        raise PermissionError

    monkeypatch.setattr(os, "open", record)
    monkeypatch.setattr(os, "fchmod", refuse)
    with pytest.raises(PermissionError):
        runfiles.open_log(tmp_path / "run.log")
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(opened[0])


@pytest.mark.parametrize("name", ["", "../x", "x/y", "-x", "x" * 65])
def test_invalid_run_name(tmp_path: Path, name: str) -> None:
    with pytest.raises(Invalid) as caught:
        runfiles.RunFiles(tmp_path, name)
    assert (
        str(caught.value)
        == f"run name {name!r} must match [A-Za-z0-9][A-Za-z0-9_-]{{0,63}}"
    )


def test_rc_is_replaced_only_after_complete_flush(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "run.rc"
    target.write_text("old\n")
    replace = Path.replace
    events: list[str] = []
    sync = os.fsync

    def synced(fd: int) -> None:
        directory = stat.S_ISDIR(os.fstat(fd).st_mode)
        assert target.read_bytes() == (b"124\n" if directory else b"old\n")
        events.append("directory-sync" if directory else "sync")
        sync(fd)

    def replaced(path: Path, destination: Path) -> Path:
        assert target.read_text() == "old\n"
        assert path.parent == tmp_path
        assert path.read_text() == "124\n"
        assert path.stat().st_mode & 0o777 == 0o600
        events.append("replace")
        return replace(path, destination)

    monkeypatch.setattr(os, "fsync", synced)
    monkeypatch.setattr(Path, "replace", replaced)
    runfiles.atomic(target, "124\n")
    assert target.read_text() == "124\n"
    assert target.stat().st_mode & 0o777 == 0o600
    assert events == ["sync", "replace", "directory-sync"]


def test_appended_index_end_row_records_its_layout_version(tmp_path: Path) -> None:
    run = IndexRun(request.parse(BUILD), "a", "example", 1.0, None, None)
    runfiles.append(tmp_path, index_entry(run, 0, ended=2.0))
    (row,) = read_jsonl(tmp_path / "index.jsonl")
    assert row["index_v"] == runfiles.INDEX_VERSION == 1
    assert runfiles.latest(tmp_path)["a"]["index_v"] == 1


@pytest.mark.parametrize("key", ["rc", "exit_code"])
def test_index_keeps_last_line(tmp_path: Path, key: str) -> None:
    assert runfiles.latest(tmp_path) == {}
    lines: list[dict[str, object]] = [
        {"v": 1, "run": "a", "state": "running", "trace_id": None},
        {"v": 1, "run": "b", "state": "running", "trace_id": None},
        {"v": 1, "run": "a", "state": "ended", "trace_id": None, key: 0},
    ]
    for line in lines:
        runfiles.append(tmp_path, line)
    ended = {"v": 1, "run": "a", "state": "ended", "trace_id": None, "exit_code": 0}
    assert runfiles.latest(tmp_path) == {"a": ended, "b": lines[1]}
    assert read_jsonl(tmp_path / "index.jsonl") == lines
    assert (tmp_path / "index.jsonl").stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "index.lock").stat().st_mode & 0o777 == 0o600


def test_waiting_append_opens_index_after_lock(tmp_path: Path) -> None:
    runfiles.append(tmp_path, {"run": "old"})
    code = """\
import sys
from pathlib import Path
from tbhbdev.agent import runfiles
print('ready', flush=True)
runfiles.append(Path(sys.argv[1]), {'run': 'new'})
"""
    with (tmp_path / "index.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        inode = os.fstat(lock.fileno()).st_ino
        child = subprocess.Popen(
            [sys.executable, "-c", code, str(tmp_path)],
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            assert child.stdout is not None
            assert child.stdout.readline() == "ready\n"
            replacement = tmp_path / "replacement"
            replacement.write_text('{"run":"replacement"}\n')
            replacement.replace(tmp_path / "index.jsonl")
            fcntl.flock(lock, fcntl.LOCK_UN)
            assert child.wait(timeout=10) == 0
        finally:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=10)
    assert (tmp_path / "index.lock").stat().st_ino == inode
    assert runfiles.latest(tmp_path) == {
        "replacement": {"run": "replacement"},
        "new": {"run": "new"},
    }


def test_nonblocking_acquisition_returns_while_the_file_is_locked(
    tmp_path: Path,
) -> None:
    path = tmp_path / "lock"
    path.touch()
    with ThreadPoolExecutor(max_workers=1) as workers, path.open("rb") as competing:
        with locks.locked_path(path, os.O_RDONLY):
            attempted = workers.submit(
                locks.acquire, competing.fileno(), blocking=False
            )
            with pytest.raises(BlockingIOError):
                attempted.result(timeout=5)
        locks.acquire(competing.fileno(), blocking=False)


def test_locked_path_can_lock_a_directory(tmp_path: Path) -> None:
    with locks.locked_path(tmp_path, os.O_DIRECTORY):
        competing = os.open(tmp_path, os.O_DIRECTORY)
        try:
            with pytest.raises(BlockingIOError):
                locks.acquire(competing, blocking=False)
        finally:
            os.close(competing)


def test_locked_path_rejects_a_symlink_when_no_follow_is_requested(
    tmp_path: Path,
) -> None:
    target = tmp_path / "target"
    target.touch()
    path = tmp_path / "lock"
    path.symlink_to(target)
    with (
        pytest.raises(OSError, match=os.strerror(errno.ELOOP)) as error,
        locks.locked_path(path, os.O_RDONLY | os.O_NOFOLLOW),
    ):
        pytest.fail("opened the symlink target")
    assert error.value.errno == errno.ELOOP


def test_private_directory_mode_at_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "nested" / "runs"
    chmod = Path.chmod

    def checked(path: Path, mode: int) -> None:
        assert path == root
        assert path.stat().st_mode & 0o777 == 0o700
        chmod(path, mode)

    monkeypatch.setattr(Path, "chmod", checked)
    previous = os.umask(0)
    try:
        assert runfiles.private_dir(root) == root
    finally:
        os.umask(previous)


def test_index_creation_mode_and_lock_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked = runfiles.locked
    calls: list[Path] = []

    @contextmanager
    def checked(path: Path) -> Generator[None]:
        calls.append(path)
        assert path.name == "index.lock"
        with locked(path):
            yield

    monkeypatch.setattr(runfiles, "locked", checked)
    previous = os.umask(0)
    try:
        runfiles.append(tmp_path, {"run": "example"})
    finally:
        os.umask(previous)
    assert (tmp_path / "index.jsonl").stat().st_mode & 0o777 == 0o600
    assert runfiles.latest(tmp_path) == {"example": {"run": "example"}}
    assert calls == [tmp_path / "index.lock", tmp_path / "index.lock"]


@pytest.mark.parametrize("failure", ["write", "replace", "directory"])
def test_atomic_failure_preserves_old_file_and_moves_temporary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    target = tmp_path / "example.rc"
    target.write_text("old")
    replace = Path.replace
    fsync = os.fsync

    def checked_replace(path: Path, destination: Path) -> Path:
        if failure == "replace" and destination == target:
            raise OSError
        return replace(path, destination)

    def checked_sync(fd: int) -> None:
        directory = stat.S_ISDIR(os.fstat(fd).st_mode)
        if (failure == "directory") == directory and failure != "replace":
            raise OSError
        fsync(fd)

    monkeypatch.setattr(Path, "replace", checked_replace)
    monkeypatch.setattr(os, "fsync", checked_sync)
    with pytest.raises(OSError, match=r"^$"):
        runfiles.atomic(target, "new")
    assert target.read_text() == ("new" if failure == "directory" else "old")
    if failure != "directory":
        failed = list(tmp_path.glob(".failed-*/incomplete"))
        assert len(failed) == 1
        assert {p.name for p in failed[0].parent.iterdir()} == {"incomplete"}
        assert failed[0].read_text() == "new"
        assert {p.name for p in tmp_path.iterdir()} == {
            target.name,
            failed[0].parent.name,
            "xdg",
        }


def test_two_concurrent_request_claims_have_one_winner(tmp_path: Path) -> None:
    code = """\
import sys
from pathlib import Path
from tbhbdev.agent import runfiles
from tbhbdev.agent.decisions import request
import json
print('ready', flush=True)
sys.stdin.readline()
try:
    runfiles.RunFiles(Path(sys.argv[1]), 'example').receive(
        request.parse(json.loads(sys.argv[2]))
    )
except FileExistsError:
    sys.exit(2)
"""
    children = [
        subprocess.Popen(
            [sys.executable, "-c", code, str(tmp_path), json.dumps(BUILD)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    try:
        for child in children:
            assert child.stdout is not None
            assert child.stdout.readline() == "ready\n"
        for child in children:
            assert child.stdin is not None
            child.stdin.write("go\n")
            child.stdin.flush()
        assert sorted(child.wait(timeout=10) for child in children) == [0, 2]
        assert json.loads((tmp_path / "example.request.json").read_text()) == BUILD
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=10)


def test_claim_mode_ignores_permissive_umask(tmp_path: Path) -> None:
    files = runfiles.RunFiles(tmp_path, "example")
    previous = os.umask(0)
    try:
        files.receive(request.parse(BUILD))
    finally:
        os.umask(previous)
    assert files.path("request.json").stat().st_mode & 0o777 == 0o600


def test_atomic_opens_only_a_directory_for_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[int] = []
    original = os.open

    def checked(path: str | Path, flags: int, mode: int = 0o777) -> int:
        if path == tmp_path:
            assert flags == os.O_RDONLY | os.O_DIRECTORY
            opened.append(flags)
        return original(path, flags, mode)

    monkeypatch.setattr(os, "open", checked)
    runfiles.atomic(tmp_path / "example.rc", "0\n")
    assert opened == [os.O_RDONLY | os.O_DIRECTORY]


@pytest.mark.parametrize(
    "plant", ["regular", "symlink", "fifo", "owner", "oversized", "limit", "missing"]
)
def test_final_answer_copy_is_bounded_owned_and_atomic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, plant: str
) -> None:
    source = tmp_path / "final"
    destination = tmp_path / "output"
    destination.write_text("old")
    if plant == "symlink":
        source.symlink_to(destination)
    elif plant == "fifo":
        os.mkfifo(source)
        opened = os.open

        def checked(path: str | Path, flags: int, *, dir_fd: int | None = None) -> int:
            if dir_fd is not None:
                assert flags & os.O_NONBLOCK
            return opened(path, flags, dir_fd=dir_fd)

        monkeypatch.setattr(os, "open", checked)
    elif plant != "missing":
        source.write_text(
            "x" * (16 * 1024 * 1024 + (1 if plant == "oversized" else 0))
            if plant in ("limit", "oversized")
            else "answer"
        )
    if plant == "owner":
        monkeypatch.setattr(os, "getuid", lambda: source.stat().st_uid + 1)
    if plant in ("regular", "limit"):
        runfiles.copy_final(source, destination)
        assert destination.read_bytes() == source.read_bytes()
        assert destination.stat().st_mode & 0o777 == 0o600
    else:
        with pytest.raises((OSError, runfiles.Invalid)) as caught:
            runfiles.copy_final(source, destination)
        if plant in ("owner", "fifo", "oversized"):
            assert str(caught.value) == (
                "final answer exceeds 16 MiB"
                if plant == "oversized"
                else "final answer is not an owned regular file"
            )
        assert destination.read_text() == "old"


def test_owned_reader_reports_limits_and_type(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "input"
    source.write_text("a" * 1048577)
    with pytest.raises(runfiles.Invalid) as caught:
        runfiles.read_owned(source, 1048576, "example")
    assert str(caught.value) == "example exceeds 1 MiB"
    source.write_text("regular")
    monkeypatch.setattr(os, "getuid", lambda: source.stat().st_uid + 1)
    with pytest.raises(runfiles.Invalid) as caught:
        runfiles.read_owned(source, 1048576, "example")
    assert str(caught.value) == "example is not an owned regular file"


def test_owned_reader_pins_parent_and_bounds_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "input"
    source.write_text("data")
    opened = os.open

    def checked(path: str | Path, flags: int, *, dir_fd: int | None = None) -> int:
        expected = os.O_RDONLY | os.O_NOFOLLOW
        if path == tmp_path:
            assert dir_fd is None
            expected |= os.O_DIRECTORY
        else:
            assert path == "input"
            assert dir_fd is not None
            expected |= os.O_NONBLOCK
        assert flags == expected
        return opened(path, flags, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", checked)
    bounded_file_reads(monkeypatch, 1048577)
    assert runfiles.read_owned(source, 1048576, "example") == "data"


def test_write_atomic_creates_mode_600_and_syncs_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "state.txt"
    target.write_text("old\n")
    replace = Path.replace
    sync = os.fsync
    events: list[str] = []

    def synced(fd: int) -> None:
        is_dir = stat.S_ISDIR(os.fstat(fd).st_mode)
        assert target.read_text() == ("new\n" if is_dir else "old\n")
        events.append("dir-sync" if is_dir else "file-sync")
        sync(fd)

    def replaced(path: Path, destination: Path) -> Path:
        assert target.read_text() == "old\n"
        assert path.parent == tmp_path
        assert path.read_text() == "new\n"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        events.append("replace")
        return replace(path, destination)

    monkeypatch.setattr(os, "fsync", synced)
    monkeypatch.setattr(Path, "replace", replaced)
    previous = os.umask(0)
    try:
        support_files.write_atomic(target, "new\n")
    finally:
        os.umask(previous)
    assert target.read_text() == "new\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert events == ["file-sync", "replace", "dir-sync"]


def test_write_atomic_interrupted_before_rename_preserves_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "state.txt"
    target.write_text("old\n")

    replace = Path.replace

    def failing_replace(path: Path, destination: Path) -> Path:
        if destination == target:
            raise OSError
        return replace(path, destination)

    monkeypatch.setattr(Path, "replace", failing_replace)
    with pytest.raises(OSError, match=r"^$"):
        support_files.write_atomic(target, "new\n")
    assert target.read_text() == "old\n"
    failed = list(tmp_path.glob(".failed-*/incomplete"))
    assert len(failed) == 1
    assert failed[0].read_text() == "new\n"


def test_sync_directory_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []
    original_open = os.open

    def checked_open(
        path: str | os.PathLike[str], flags: int, mode: int = 0o777
    ) -> int:
        if path == tmp_path:
            seen.append(flags)
        return original_open(path, flags, mode)

    monkeypatch.setattr(os, "open", checked_open)
    support_files.sync_directory(tmp_path)
    support_files.sync_directory(tmp_path, follow_symlinks=False)
    assert seen == [
        os.O_RDONLY | os.O_DIRECTORY,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
    ]


def test_read_text_returns_text_or_none(tmp_path: Path) -> None:
    missing = tmp_path / "missing.txt"
    assert support_files.read_text(missing) is None
    missing.write_text("hello\n")
    assert support_files.read_text(missing) == "hello\n"


def test_plan_files_returns_only_regular_markdown_files(tmp_path: Path) -> None:
    plans = runfiles.private_dir(tmp_path / "plans")
    (plans / "notes.txt").write_text("notes")
    (plans / "ignored.md").mkdir()
    target = tmp_path / "outside.md"
    target.write_text("# Outside\n")
    (plans / "link.md").symlink_to(target)
    plan = plans / "plan.md"
    plan.write_text("# Plan\n")
    assert runfiles.plan_files(plans) == [plan]
