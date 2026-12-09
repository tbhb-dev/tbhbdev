"""Filesystem fake and source tree shared by the o11y CLI tests."""

import os
import stat
from dataclasses import dataclass, field, replace
from pathlib import Path

from tbhbops_cli import cli
from tbhbops_cli.o11y import filesystem

DATA = Path("/data")
SOURCE = Path("/stack")
ALERTING = (
    "uid: discord\n"
    "# @O11Y_ALERT_EMAIL@ begin\n"
    "type: email\n"
    "addresses: $__env{O11Y_ALERT_EMAIL_TO}\n"
    "# @O11Y_ALERT_EMAIL@ end\n"
    "# @O11Y_ALERT_EMAIL@ off begin\n"
    "deleteContactPoints: email\n"
    "# @O11Y_ALERT_EMAIL@ off end\n"
)


@dataclass
class Fake:
    files: dict[Path, str] = field(default_factory=dict)
    modes: dict[Path, int] = field(default_factory=lambda: {DATA: stat.S_IFDIR | 0o755})
    owners: dict[Path, tuple[int, int]] = field(default_factory=dict)
    denied: set[Path] = field(default_factory=set)
    denied_calls: set[tuple[str, Path]] = field(default_factory=set)
    calls: list[tuple[object, ...]] = field(default_factory=list)

    def temporary_directory(self) -> Path:
        self.mkdir(Path("/temporary"))
        return Path("/temporary")

    def check(self, operation: str, path: Path) -> None:
        if (operation, path) in self.denied_calls or (
            "open",
            path,
        ) in self.denied_calls:
            msg = "sensitive exception text"
            raise PermissionError(msg)

    def prepare_output(self, path: Path) -> Path:
        for directory in (*reversed(path.parents), path):
            self.mkdir(directory)
        return path

    def lstat(self, path: Path) -> os.stat_result | None:
        self.check("lstat", path)
        if path in self.modes:
            return os.stat_result(
                (
                    self.modes[path],
                    0,
                    0,
                    1,
                    0,
                    0,
                    len(self.files.get(path, "")),
                    0,
                    0,
                    0,
                )
            )
        return None

    def socket_lstat(self, path: Path) -> os.stat_result | None:
        return self.lstat(path)

    def read_text(self, path: Path) -> str:
        self.check("read_text", path)
        if path in self.denied:
            msg = "sensitive exception text"
            raise PermissionError(msg)
        return self.files[path]

    def read_bytes(self, path: Path) -> bytes:
        return self.read_text(path).encode("latin1")

    def write_atomic(self, path: Path, text: str | bytes, mode: int) -> None:
        self.calls.append(("write", path, mode))
        self.files[path] = text.decode("latin1") if isinstance(text, bytes) else text
        self.modes[path] = stat.S_IFREG | mode

    def mkdir(self, path: Path) -> None:
        self.calls.append(("mkdir", path))
        self.modes[path] = stat.S_IFDIR | 0o700

    def chown(self, path: Path, uid: int, gid: int) -> None:
        self.calls.append(("chown", path, uid, gid))
        self.owners[path] = uid, gid

    def chmod(self, path: Path, mode: int) -> None:
        self.calls.append(("chmod", path, mode))
        self.modes[path] = stat.S_IFMT(self.modes[path]) | mode

    def list_dir(self, path: Path) -> tuple[str, ...]:
        self.check("list_dir", path)
        return tuple(sorted(p.name for p in self.modes if p.parent == path))

    def unlink(self, path: Path) -> None:
        self.calls.append(("unlink", path))
        del self.files[path]
        del self.modes[path]

    def rmdir(self, path: Path) -> None:
        self.calls.append(("rmdir", path))
        del self.modes[path]

    def rename(self, source: Path, target: Path) -> None:
        self.calls.append(("rename", source, target))
        for path in list(self.modes):
            if path == source or source in path.parents:
                new = target / path.relative_to(source)
                self.modes[new] = self.modes.pop(path)
                if path in self.files:
                    self.files[new] = self.files.pop(path)


def world(fs: Fake, uid: int = 0) -> cli.System:
    return replace(
        cli.real_system(), filesystem=fs, euid=uid, choice=lambda charset: charset[0]
    )


def render_fixture(fs: filesystem.Filesystem, source: Path = SOURCE) -> None:
    fs.mkdir(source)
    fs.mkdir(source / "config")
    fs.mkdir(source / "config/grafana")
    fs.mkdir(source / "config/grafana/provisioning")
    fs.mkdir(source / "config/loki")
    fs.mkdir(source / "config/loki/empty")
    fs.write_atomic(source / "compose.yaml", b"compose\r\n", 0o644)
    fs.write_atomic(source / "compose.tools.yaml", b"tools\n", 0o644)
    fs.write_atomic(
        source / "config/grafana/provisioning/alerting.yaml", ALERTING, 0o644
    )
    fs.write_atomic(
        source / "config/grafana/rules.yaml",
        "@O11Y_DISK_RESERVE_GB@ @O11Y_DISK_RESERVE_BYTES@\n",
        0o644,
    )
    fs.write_atomic(source / "config/loki/config.yaml", b"loki\x00\xff", 0o600)
    fs.write_atomic(source / "config/loki/executable", b"executable", 0o710)
