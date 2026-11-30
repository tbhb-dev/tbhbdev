"""Per-run Bazel launchers route a run's Bazel calls through the wrapper."""

import os
import stat
from pathlib import Path

from tbhbdev.alpha.agent.run_host import bazel_launchers


def executable(path: Path, text: str = "#!/bin/sh\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_script_names_the_real_bazel_and_runs_the_wrapper() -> None:
    text = bazel_launchers.script("/pins/my bazelisk", "'/opt/my tbhbdev'")

    assert text.startswith("#!/bin/sh\n")
    assert "TBHBDEV_BAZEL_REAL='/pins/my bazelisk'\n" in text
    assert "export TBHBDEV_BAZEL_REAL\n" in text
    assert text.endswith("exec '/opt/my tbhbdev' bazel-wrapper \"$@\"\n")


def test_pinned_bazelisk_wins_over_bazel(tmp_path: Path) -> None:
    pinned = executable(tmp_path / "pin" / "bazelisk")
    executable(tmp_path / "usr" / "bazel")
    search = f"{tmp_path / 'usr'}:{tmp_path / 'pin'}"

    found = bazel_launchers.find_real(search, tmp_path / "launchers")

    assert found == str(pinned)


def test_launcher_directory_is_never_the_real_bazel(tmp_path: Path) -> None:
    run = tmp_path / "run"
    executable(run / bazel_launchers.LAUNCHER_DIR / "bazelisk")
    real = executable(tmp_path / "usr" / "bazel")
    search = f"{run / bazel_launchers.LAUNCHER_DIR}:{tmp_path / 'usr'}"

    assert bazel_launchers.install(run, search, "tbhbdev") is not None
    again = bazel_launchers.find_real(search, run / bazel_launchers.LAUNCHER_DIR)

    assert again == str(real)
    text = (run / bazel_launchers.LAUNCHER_DIR / "bazel").read_text(encoding="utf-8")
    assert str(real) in text


def test_no_bazel_adds_no_directory(tmp_path: Path) -> None:
    assert bazel_launchers.install(tmp_path, str(tmp_path / "empty"), "tbhbdev") is None
    assert not (tmp_path / bazel_launchers.LAUNCHER_DIR).exists()


def test_install_writes_private_executable_launchers(tmp_path: Path) -> None:
    real = executable(tmp_path / "usr" / "bazelisk")

    directory = bazel_launchers.install(tmp_path / "run", str(real.parent), "tbhbdev")

    assert directory is not None
    assert directory == str(tmp_path / "run" / bazel_launchers.LAUNCHER_DIR)
    for name in bazel_launchers.NAMES:
        assert os.access(Path(directory) / name, os.X_OK)
