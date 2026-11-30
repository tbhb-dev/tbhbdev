"""A run's Bazel launcher reaches the real binary with its arguments intact."""

import stat
import subprocess  # nosec B404
from pathlib import Path

from tbhbdev.alpha.agent.run_host import bazel_launchers


def executable(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_launcher_passes_arguments_to_the_real_binary(tmp_path: Path) -> None:
    out = tmp_path / "args.txt"
    real = executable(
        tmp_path / "usr" / "bazelisk",
        f'#!/bin/sh\nprintf "%s\\n" "$@" > {out}\n',
    )
    # A stand-in for `tbhbdev bazel-wrapper`: runs the named real binary.
    program = executable(
        tmp_path / "tbhbdev",
        '#!/bin/sh\nshift\nexec "$TBHBDEV_BAZEL_REAL" "$@"\n',
    )
    directory = bazel_launchers.install(
        tmp_path / "run", str(real.parent), str(program)
    )
    assert directory is not None

    for name in bazel_launchers.NAMES:
        result = subprocess.run(  # nosec B603
            [str(Path(directory) / name), "test", "--flag=a b", "//x:y"],
            check=False,
        )
        assert result.returncode == 0
        assert out.read_text(encoding="utf-8").splitlines() == [
            "test",
            "--flag=a b",
            "//x:y",
        ]
        out.unlink()
