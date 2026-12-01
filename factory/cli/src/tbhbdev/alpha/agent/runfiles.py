"""Private run files and the host's append-only index."""

import fcntl
import json
import os
import re
import shutil
import stat
import subprocess  # nosec B404
import tempfile
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.agent.decisions import request
from tbhbdev.alpha.agent.decisions import runfiles_names
from tbhbdev.alpha.agent.model import NAME, Invalid

if TYPE_CHECKING:
    from collections.abc import Generator
    from typing import TextIO

    from tbhbdev.alpha.agent.model import RunRequest

INDEX = "index.jsonl"
INDEX_LOCK = "index.lock"
# Layout version of an index row: bump it when a field is renamed or removed,
# so readers outside the repo can tell which field names a row uses.
INDEX_VERSION = 1
_RUN_LOG_MODE = 0o640
_RUN_DIR_ACL_MODE = 0o750


def state_home(home: Path) -> Path:
    state = os.environ.get("XDG_STATE_HOME")
    if state is not None and Path(state).is_absolute():
        return Path(state)
    return home / ".local" / "state"


def private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def has_run_log_acl(path: Path) -> bool:
    with suppress(FileNotFoundError):
        if path.stat().st_mode == stat.S_IFDIR | _RUN_DIR_ACL_MODE and (
            getfacl := shutil.which("getfacl")
        ):
            acl = subprocess.run(  # nosec B603
                [
                    getfacl,
                    "--omit-header",
                    "--absolute-names",
                    "--access",
                    "--",
                    str(path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            return (
                acl.returncode == 0
                and acl.stdout.rstrip() == runfiles_names.ALLOY_ACCESS_ACL
            )
    return False


def atomic(path: Path, text: str) -> None:
    """Replace PATH with a complete, mode-600 file on the same filesystem."""
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        Path(temporary).replace(path)
    except BaseException:
        failed = Path(tempfile.mkdtemp(prefix=".failed-", dir=path.parent))
        Path(temporary).replace(failed / "incomplete")
        raise
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def read_owned(source: Path, limit: int, label: str) -> str:
    """Read bounded data through a pinned parent without following a link."""
    directory = os.open(source.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(
            source.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
    finally:
        os.close(directory)
    with os.fdopen(fd, "rb") as incoming:
        metadata = os.fstat(incoming.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid():
            message = f"{label} is not an owned regular file"
            raise Invalid(message)
        data = incoming.read(limit + 1)
        if len(data) > limit:
            message = f"{label} exceeds {limit // (1024 * 1024)} MiB"
            raise Invalid(message)
    return data.decode()


def copy_final(source: Path, destination: Path) -> None:
    """Copy a bounded, owned regular file as data, after the harness stops."""
    atomic(destination, read_owned(source, 16 * 1024 * 1024, "final answer"))


@contextmanager
def locked(path: Path) -> Generator[None]:
    """Lock a stable sibling file, never a file that gets replaced."""
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@contextmanager
def try_lock(path: Path) -> Generator[bool]:
    """Check the supervisor's lock without waiting or creating its file."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        yield True
        return
    with os.fdopen(fd, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            free = True
        except BlockingIOError:
            free = False
        yield free


class RunFiles:
    def __init__(self, root: Path, name: str) -> None:
        if not NAME.fullmatch(name):
            message = f"run name {name!r} must match {NAME.pattern}"
            raise Invalid(message)
        # chmod 0700 would clear the mask and disable the named ACL entry.
        self.root = root if has_run_log_acl(root) else private_dir(root)
        self.name = name
        self.uncertain = False

    def path(self, suffix: str) -> Path:
        return self.root / f"{self.name}.{suffix}"

    def exit_code_path(self) -> Path:
        return exit_code_path(self.root, self.name)

    def write(self, suffix: str, text: str) -> None:
        if suffix == "log":
            append_text(self.path(suffix), text)
        else:
            atomic(self.path(suffix), text)

    def receive(self, value: RunRequest) -> None:
        fd = os.open(
            self.path("request.json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
        )
        with os.fdopen(fd, "w") as out:
            out.write(json.dumps(request.to_dict(value)) + "\n")
            out.flush()
            os.fsync(out.fileno())


def exit_code_path(root: Path, name: str) -> Path:
    path = root / f"{name}{runfiles_names.EXIT_CODE}"
    if path.exists(follow_symlinks=False):
        return path
    return root / f"{name}{runfiles_names.LEGACY_EXIT_CODE}"


def canonical_record(line: dict[str, object]) -> dict[str, object]:
    """Read the legacy exit code while preserving an explicit new value."""
    legacy_key = runfiles_names.LEGACY_EXIT_CODE.removeprefix(".")
    if legacy_key in line:
        line = line.copy()
        line.setdefault("exit_code", line.pop(legacy_key))
    return line


def append(root: Path, line: dict[str, object]) -> None:
    """Open the index only after acquiring its stable lock."""
    with locked(root / INDEX_LOCK):
        append_text(root / INDEX, json.dumps(line) + "\n")


def index_entries(text: str) -> dict[str, dict[str, object]]:
    rows = map(json.loads, text.splitlines())
    return {str(row["run"]): canonical_record(row) for row in rows}


def latest(root: Path) -> dict[str, dict[str, object]]:
    """Reduce the index to its last line per run, without rewriting it."""
    with locked(root / INDEX_LOCK):
        path = root / INDEX
        return index_entries(path.read_text()) if path.exists() else {}


def _log_fd(path: str, flags: int) -> int:
    fd = os.open(path, flags | os.O_NOFOLLOW, 0o600)
    try:
        if stat.S_IMODE(os.fstat(fd).st_mode) != _RUN_LOG_MODE:
            os.fchmod(fd, _RUN_LOG_MODE)
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_log(path: Path) -> TextIO:
    """Open a run log and enable read access for its inherited Alloy ACL."""
    return open(path, "a", encoding="utf-8", opener=_log_fd)


def append_text(path: Path, text: str) -> None:
    if path.suffix == runfiles_names.LOG:
        stream = open_log(path)
    else:
        fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        stream = os.fdopen(fd, "a")
    with stream as out:
        out.write(text)
        out.flush()
        os.fsync(out.fileno())


_RECORD_LIMIT = 512
_HEX_OID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def _read_record(runs_dir: Path, name: str, suffix: str) -> str | None:
    try:
        return read_owned(runs_dir / f"{name}{suffix}", _RECORD_LIMIT, suffix).strip()
    except OSError, ValueError:
        return None


def read_published_head(runs_dir: Path, name: str) -> str | None:
    """Return the verified published commit OID from run records."""
    branch = _read_record(runs_dir, name, runfiles_names.BRANCH)
    recorded = _read_record(runs_dir, name, runfiles_names.HEAD)
    if not branch or recorded is None or not _HEX_OID.fullmatch(recorded):
        return None
    return recorded
