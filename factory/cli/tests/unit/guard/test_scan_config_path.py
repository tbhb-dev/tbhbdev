"""A run reads the scan config its launch shipped, and a host the home file."""

from typing import TYPE_CHECKING

import pytest

import tbhbdev
from tbhbdev.guard import scan_config_path as path

if TYPE_CHECKING:
    from pathlib import Path


def launched(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Place the CLI package in a run bundle `run.1.cli`; its folder of runs."""
    runs = tmp_path / "agent-runs"
    module = runs / "run.1.cli" / "lib" / "tbhbdev" / "__init__.py"
    monkeypatch.setattr(tbhbdev, "__file__", str(module))
    return runs


def test_a_launch_reads_the_scan_config_beside_its_bundle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    runs = launched(monkeypatch, tmp_path)
    runs.mkdir()
    shipped = runs / "run.1.scan.toml"
    shipped.write_text("")

    assert path.resolve() == shipped


def test_a_launch_without_a_scan_config_refuses_despite_the_home_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    launched(monkeypatch, tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    home_file = tmp_path / "home" / ".config" / "gitleaks" / "private.toml"
    home_file.parent.mkdir(parents=True)
    home_file.write_text("")

    with pytest.raises(SystemExit, match="the launch didn't include a scan config"):
        path.resolve()


def test_outside_a_launch_the_home_file_is_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(tbhbdev, "__file__", "/usr/lib/tbhbdev/x.py")
    monkeypatch.setenv("HOME", str(tmp_path))

    assert path.resolve() == tmp_path / ".config" / "gitleaks" / "private.toml"
