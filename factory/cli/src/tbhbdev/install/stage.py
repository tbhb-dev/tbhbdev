"""Stage a release build of the Go CLI in a temporary directory and verify it.

The asset for this OS and CPU is downloaded with the release manifest, checked
against its SHA-256 digest, and run with `--version --json`. The version it
reports must carry the commit it was asked for. Any failure removes the
directory and raises `StageError`.
"""

import hashlib
import json
import platform
import re
import shutil
import stat
import subprocess  # nosec B404
import tempfile
from pathlib import Path
from urllib.request import urlopen

MANIFEST = "SHA256SUMS"
SYSTEMS = {"Darwin": "darwin", "Linux": "linux"}
CPUS = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}
COMMIT = re.compile(r"[0-9a-f]{40}")
STAMP_LENGTH = 12
TIMEOUT = 30


class StageError(Exception):
    """The release could not be staged or did not verify."""


def asset_name(system: str, machine: str) -> str:
    """The release asset for SYSTEM and MACHINE, as `platform` names them."""
    if system not in SYSTEMS or machine.lower() not in CPUS:
        message = f"unsupported platform: {system} {machine}"
        raise StageError(message)
    return f"tbhbdev-next_{SYSTEMS[system]}_{CPUS[machine.lower()]}"


def download(base_url: str, name: str) -> bytes:
    """The bytes at BASE_URL/NAME."""
    url = f"{base_url.rstrip('/')}/{name}"
    try:
        with urlopen(url, timeout=TIMEOUT) as response:  # noqa: S310  # nosec B310
            return bytes(response.read())
    except (OSError, ValueError) as exc:
        message = f"download failed: {url}: {exc}"
        raise StageError(message) from exc


def stage(commit: str, base_url: str) -> Path:
    """Download, verify and return the executable of COMMIT's release at BASE_URL."""
    if not COMMIT.fullmatch(commit):
        message = f"commit must be 40 hex digits: {commit!r}"
        raise StageError(message)
    name = asset_name(platform.system(), platform.machine())
    data = download(base_url, name)
    manifest = download(base_url, MANIFEST).decode(errors="replace")
    listed = dict(
        line.split("  ", 1)[::-1] for line in manifest.splitlines() if "  " in line
    )
    digest = hashlib.sha256(data).hexdigest()
    if listed.get(name) != digest:
        message = f"checksum mismatch for {name}: got {digest}"
        raise StageError(message)
    directory = Path(tempfile.mkdtemp(prefix="tbhbdev-stage-"))
    executable = directory / "tbhbdev"
    try:
        executable.write_bytes(data)
        executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
        check_stamp(executable, f"0.0.0-{commit[:STAMP_LENGTH]}")
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return executable


def check_stamp(executable: Path, expected: str) -> None:
    """Require EXECUTABLE's `--version --json` to report EXPECTED."""
    try:
        done = subprocess.run(  # nosec B603
            [str(executable), "--version", "--json"],
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=True,
        )
        reported = json.loads(done.stdout)["version"]
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        TypeError,
    ) as exc:
        message = f"stamp check failed: {exc}"
        raise StageError(message) from exc
    if reported != expected:
        message = f"stamp mismatch: reports {reported!r}, expected {expected!r}"
        raise StageError(message)
