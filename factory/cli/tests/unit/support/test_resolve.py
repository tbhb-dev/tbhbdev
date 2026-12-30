"""Tests for resolving executables from checkout pins."""

import shutil
import subprocess
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from tbhbdev.support.resolve import install_pins, resolve

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    top = tmp_path / "checkout"
    top.mkdir()
    (top / "mise.toml").write_text('[tools]\nvale = "3.28.1"\n', encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setenv("MISE_DATA_DIR", str(tmp_path / "mise"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)

    which = shutil.which

    def without_system_mise(command: str, *, path: str | None = None) -> str | None:
        if command == "mise" and path is not None:
            path = path.removesuffix(":/opt/homebrew/bin:/usr/local/bin")
        return which(command, path=path)

    monkeypatch.setattr(shutil, "which", without_system_mise)
    return top


def executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_installed_pin_beats_path_without_starting_a_process(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = checkout.parent
    older = executable(home / "mise/installs/vale/3.25.1/vale")
    path_copy = home / "bin/vale"
    path_copy.parent.mkdir()
    path_copy.symlink_to(older)
    pin = executable(home / "mise/installs/vale/3.28.1/vale")
    executable(home / "bin/mise")
    run = Mock(side_effect=AssertionError("a process was started"))
    monkeypatch.setattr(subprocess, "run", run)

    assert resolve("vale", checkout) == str(pin)
    run.assert_not_called()


def test_xdg_install_for_backend_key(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (checkout / "mise.toml").write_text(
        '[tools]\n"aqua:boyter/scc" = "4.1.0"\n', encoding="utf-8"
    )
    monkeypatch.delenv("MISE_DATA_DIR")
    data = checkout.parent / "data"
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    pin = executable(data / "mise/installs/aqua-boyter-scc/4.1.0/.mise-bins/scc")

    assert resolve("scc", checkout) == str(pin)


@pytest.mark.parametrize("mise_dir", ["bin", ".local/bin"])
def test_installs_before_resolving_the_pin(
    checkout: Path, monkeypatch: pytest.MonkeyPatch, mise_dir: str
) -> None:
    mise = executable(checkout.parent / mise_dir / "mise")
    pin = checkout.parent / "mise/installs/vale/3.28.1/vale"
    spec = "vale@3.28.1"
    install = [str(mise), "install", spec]
    which = [str(mise), "which", "vale", f"--tool={spec}"]
    commands = {tuple(install): "", tuple(which): f"{pin}\n"}

    def fake_mise(
        command: list[str], *, cwd: Path, **_options: object
    ) -> subprocess.CompletedProcess[str]:
        assert cwd == checkout
        if command == install:
            executable(pin)
        return subprocess.CompletedProcess(command, 0, commands[tuple(command)], "")

    run = Mock(side_effect=fake_mise)
    monkeypatch.setattr(subprocess, "run", run)

    assert resolve("vale", checkout) == str(pin)
    assert [record.args for record in run.call_args_list] == [(install,), (which,)]


def test_missing_mise_falls_back_to_bazel(checkout: Path) -> None:
    shim = executable(checkout / ".bazel_env/bin/vale")
    raw = executable(checkout / ".bazel_env/bin/vale-raw")

    assert resolve("vale", checkout) == str(shim)
    assert resolve("vale", checkout, unwrapped=True) == str(raw)


def test_install_pins_reports_missing_mise(checkout: Path) -> None:
    assert install_pins(checkout, checkout.parent) == "mise not found"


_TUF = (
    "cosign bundle-based verification failed: Trust root error: TUF error: "
    "client error (Connect): bad protocol version"
)
_NPM = "aube install failed: npm provenance for cspell@10.4.0 did not verify"
_FOOTER = (
    "mise ERROR Version: 2026.11.12 macos-arm64 (2026-11-21)\n"
    "mise ERROR Run with --verbose or MISE_VERBOSE=1 for more information\n"
)


@pytest.mark.parametrize(
    ("stderr", "detail"),
    [
        (
            # One tool failed: mise repeats its reason before the footer.
            "mise ✓ node@26.15.0  2ms · already installed\n"
            f"mise ✗ cosign@3.1.5  661ms · failed: {_TUF}\n"
            "mise 13/13 · installed 0 tools · 1 failed in 690ms\n"
            f"mise ERROR Failed to install aqua:sigstore/cosign@3.1.5: {_TUF}\n"
            + _FOOTER,
            f"cosign@3.1.5 failed: {_TUF}",
        ),
        (
            # Several tools failed: only the tool lines give a reason.
            f"mise ✗ cosign@3.1.5  6.9s · failed: {_TUF}\n"
            f"mise ✗ cspell@10.4.0  1.5s · failed: {_NPM}\n"
            "mise ERROR installation failed; previous lockfiles were preserved\n"
            + _FOOTER,
            f"cosign@3.1.5 failed: {_TUF}; cspell@10.4.0 failed: {_NPM}",
        ),
        ("mise ERROR Some new failure\n" + _FOOTER, "mise ERROR Some new failure"),
    ],
)
def test_failed_pin_install_names_the_tool_and_mises_reason(
    checkout: Path, monkeypatch: pytest.MonkeyPatch, stderr: str, detail: str
) -> None:
    mise = executable(checkout.parent / "bin/mise")
    command = [str(mise), "install"]
    run = Mock(return_value=subprocess.CompletedProcess(command, 1, "", stderr))
    monkeypatch.setattr(subprocess, "run", run)

    assert install_pins(checkout, checkout.parent) == f"mise install exited 1: {detail}"


def test_missing_pin_ignores_path(checkout: Path) -> None:
    executable(checkout.parent / "bin/vale")

    with pytest.raises(SystemExit) as error:
        resolve("vale", checkout)

    assert str(error.value) == (
        f"vale 3.28.1 (pinned in {checkout}/mise.toml) is not installed "
        "and could not be installed: mise not found"
    )


@pytest.mark.parametrize(
    ("stderr", "detail"),
    [
        ("prologue\ndownload failed\n\n", "download failed"),
        (
            (
                "mise ERROR No lockfile URL found for vale@3.28.1 (--locked mode)\n"
                "mise ERROR Run with --verbose or MISE_VERBOSE=1 for more information\n"
            ),
            (
                "mise ERROR No lockfile URL found for vale@3.28.1 (--locked mode) "
                "(check mise.lock)"
            ),
        ),
    ],
)
def test_failed_install_reports_stderr(
    checkout: Path, monkeypatch: pytest.MonkeyPatch, stderr: str, detail: str
) -> None:
    mise = executable(checkout.parent / "bin/mise")
    (checkout / "mise.toml").write_text(
        '[settings]\nlocked = true\n[tools]\nvale = "3.28.1"\n', encoding="utf-8"
    )
    (checkout / "mise.lock").touch()
    command = [str(mise), "install", "vale@3.28.1"]
    run = Mock(return_value=subprocess.CompletedProcess(command, 7, "", stderr))
    monkeypatch.setattr(subprocess, "run", run)

    with pytest.raises(SystemExit) as error:
        resolve("vale", checkout)

    assert str(error.value) == (
        f"vale 3.28.1 (pinned in {checkout}/mise.toml) is not installed "
        f"and could not be installed: mise install exited 7: {detail}"
    )
    run.assert_called_once_with(
        command, cwd=checkout, capture_output=True, text=True, check=False, timeout=600
    )


@pytest.mark.parametrize(
    ("failure", "detail"),
    [
        (FileNotFoundError(), "mise not found"),
        (
            subprocess.TimeoutExpired("mise install", 600),
            "mise install exited 124: timed out after 600 seconds",
        ),
    ],
)
def test_install_process_failure_is_reported(
    checkout: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception, detail: str
) -> None:
    executable(checkout.parent / "bin/mise")
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=failure))

    with pytest.raises(SystemExit, match=detail):
        resolve("vale", checkout)


def test_install_without_an_executable_is_reported(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mise = executable(checkout.parent / "bin/mise")
    spec = "vale@3.28.1"
    missing = checkout.parent / "missing-vale"
    run = Mock(
        side_effect=[
            subprocess.CompletedProcess([str(mise), "install", spec], 0, "", ""),
            subprocess.CompletedProcess(
                [str(mise), "which", "vale", f"--tool={spec}"], 0, str(missing), ""
            ),
        ]
    )
    monkeypatch.setattr(subprocess, "run", run)

    with pytest.raises(SystemExit, match="mise which did not return an executable"):
        resolve("vale", checkout)


def test_unpinned_tool_prefers_bazel_then_path(checkout: Path) -> None:
    path = executable(checkout.parent / "bin/helper")
    shim = executable(checkout / ".bazel_env/bin/helper")

    assert resolve("helper", checkout) == str(shim)
    shim.unlink()
    assert resolve("helper", checkout) == str(path)


def test_missing_config_ignores_mise_shims(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (checkout / "mise.toml").unlink()
    shim = executable(checkout.parent / "mise/shims/vale")
    monkeypatch.setenv("PATH", str(shim.parent))

    with pytest.raises(SystemExit, match=r"^vale not found$"):
        resolve("vale", checkout)


def test_unpinned_tool_uses_the_newest_mise_install_off_path(
    checkout: Path,
) -> None:
    executable(checkout.parent / "mise/installs/cocogitto/6.0.0/x86_64/cog")
    newest = executable(checkout.parent / "mise/installs/cocogitto/7.0.0/arm64/cog")

    assert resolve("cog", checkout) == str(newest)


@pytest.mark.parametrize(
    ("versions", "expected"),
    [(("9.0.0", "10.0.0"), "10.0.0"), (("3.9.0", "3.30.0"), "3.30.0")],
)
def test_unpinned_tool_picks_the_highest_version_not_the_last_name(
    checkout: Path, versions: tuple[str, ...], expected: str
) -> None:
    for version in versions:
        executable(checkout.parent / f"mise/installs/cocogitto/{version}/cog")
    want = checkout.parent / f"mise/installs/cocogitto/{expected}/cog"

    assert resolve("cog", checkout) == str(want)


def test_unpinned_tool_skips_links_and_names_that_are_not_versions(
    checkout: Path,
) -> None:
    installs = checkout.parent / "mise/installs/cocogitto"
    real = executable(installs / "7.0.0/cog")
    executable(installs / "latest/cog")
    executable(installs / "9.0.0-rc1/cog")
    (installs / "99.0.0").symlink_to(installs / "7.0.0")

    assert resolve("cog", checkout) == str(real)
