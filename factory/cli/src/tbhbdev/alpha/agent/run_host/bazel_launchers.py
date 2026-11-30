"""Per-run `bazel` and `bazelisk` launchers that route through the Bazel wrapper."""

import os
import shlex
import shutil
lazy from pathlib import Path

LAUNCHER_DIR = "bazel-launchers"
NAMES = ("bazel", "bazelisk")
REAL_ENV = "TBHBDEV_BAZEL_REAL"


def find_real(search: str, exclude: Path) -> str | None:
    """The pinned Bazelisk, else Bazel, on `search` without the launcher directory."""
    skip = os.path.realpath(exclude)
    entries = [e for e in search.split(":") if e and os.path.realpath(e) != skip]
    path = ":".join(entries)
    return shutil.which("bazelisk", path=path) or shutil.which("bazel", path=path)


def script(real: str, program: str) -> str:
    """A launcher that names the real Bazel and runs the wrapper with the arguments.

    `program` is already quoted for the shell.
    """
    return (
        "#!/bin/sh\n"
        f"{REAL_ENV}={shlex.quote(real)}\n"
        f"export {REAL_ENV}\n"
        f'exec {program} bazel-wrapper "$@"\n'
    )


def install(tmpdir: Path, search: str, program: str) -> str | None:
    """Write the launchers under the run's tmpdir; None when no Bazel is found."""
    directory = tmpdir / LAUNCHER_DIR
    real = find_real(search, directory)
    if real is None:
        return None
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in NAMES:
        launcher = directory / name
        launcher.write_text(script(real, program), encoding="utf-8")
        launcher.chmod(0o700)
    return str(directory)
