lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev import cue_runtime as cr

PIN = "9.9.9"


def checkout(tmp_path: Path, *, installed: bool) -> Path:
    top = tmp_path / "checkout"
    top.mkdir()
    (top / "mise.toml").write_text(f'[tools]\ncue = "{PIN}"\n', encoding="utf-8")
    if installed:
        binary = tmp_path / "mise/installs/cue" / PIN / "cue"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\n", encoding="utf-8")
        binary.chmod(0o755)
    return top


def on_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *names: str) -> Path:
    """Make PATH hold one folder with the executables `names`, and no mise."""
    folder = tmp_path / "bin"
    folder.mkdir(exist_ok=True)
    for name in names:
        (folder / name).write_text("#!/bin/sh\n", encoding="utf-8")
        (folder / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    return folder


def live_in(mocker: MockerFixture, top: Path) -> None:
    """Make the module believe it lives in the checkout `top`."""
    mocker.patch.object(cr, "_own_root", autospec=True, return_value=top)


@pytest.fixture(autouse=True)
def no_mise_binary(mocker: MockerFixture) -> None:
    """Hide mise, which resolve would otherwise find under /usr/local/bin and run."""
    mocker.patch.object(
        cr.pinned_resolve, "_find_mise", autospec=True, return_value=None
    )


@pytest.fixture(autouse=True)
def pinned_data_dirs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "empty"))
    monkeypatch.setenv("MISE_DATA_DIR", str(tmp_path / "mise"))


def test_resolve_finds_the_cue_the_checkout_pins(
    mocker: MockerFixture, tmp_path: Path
) -> None:
    live_in(mocker, checkout(tmp_path, installed=True))
    assert cr.resolve() == tmp_path / "mise/installs/cue" / PIN / "cue"


def test_resolve_uses_the_given_root_outside_a_checkout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    top = checkout(tmp_path, installed=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert cr.resolve(top) == tmp_path / "mise/installs/cue" / PIN / "cue"


def test_resolve_from_a_directory_outside_any_checkout(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, tmp_path: Path
) -> None:
    live_in(mocker, checkout(tmp_path, installed=True))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert cr.resolve() == tmp_path / "mise/installs/cue" / PIN / "cue"


def test_resolve_falls_back_to_cue_on_path_when_the_pin_cannot_install(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, tmp_path: Path
) -> None:
    live_in(mocker, checkout(tmp_path, installed=False))
    monkeypatch.chdir(tmp_path)
    folder = on_path(monkeypatch, tmp_path, "cue")
    assert cr.resolve() == folder / "cue"


def test_resolve_refuses_with_one_message_when_cue_cannot_install(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, tmp_path: Path
) -> None:
    live_in(mocker, checkout(tmp_path, installed=False))
    on_path(monkeypatch, tmp_path)
    with pytest.raises(cr.CUEError, match=rf"cue {PIN} .* is not installed"):
        cr.resolve()


def test_main_prints_the_resolved_path(
    mocker: MockerFixture,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    live_in(mocker, checkout(tmp_path, installed=True))
    assert cr.main(["path"], "tbhbdev cue") == 0
    assert capsys.readouterr().out == f"{tmp_path}/mise/installs/cue/{PIN}/cue\n"


def test_main_reports_a_refusal(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    live_in(mocker, checkout(tmp_path, installed=False))
    on_path(monkeypatch, tmp_path)
    assert cr.main(["path"], "tbhbdev cue") == 1
    assert "is not installed" in capsys.readouterr().err


def test_main_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert cr.main([], "tbhbdev cue") == 2
    assert "usage" in capsys.readouterr().err


def _install_mise_cue(tmp_path: Path, version: str = PIN) -> Path:
    binary = tmp_path / "mise/installs/cue" / version / "cue"
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    binary.chmod(0o755)
    return binary


def test_resolve_finds_installed_mise_cue_outside_a_checkout(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, tmp_path: Path
) -> None:
    installed = _install_mise_cue(tmp_path)
    site_packages = tmp_path / "site-packages/tbhbdev"
    site_packages.mkdir(parents=True)
    mocker.patch.object(cr, "_own_root", autospec=True, return_value=site_packages)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    on_path(monkeypatch, tmp_path)
    assert cr.resolve() == installed


def test_resolve_finds_installed_mise_cue_for_checkout_without_cue_pin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    installed = _install_mise_cue(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    (other / "mise.toml").write_text('[tools]\ngo = "1.27.5"\n', encoding="utf-8")
    on_path(monkeypatch, tmp_path)
    assert cr.resolve(other) == installed


def test_resolve_ignores_incomplete_mise_cue_install_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "mise/installs/cue/0.0.0").mkdir(parents=True)
    other = tmp_path / "other"
    other.mkdir()
    (other / "mise.toml").write_text('[tools]\ngo = "1.27.5"\n', encoding="utf-8")
    on_path(monkeypatch, tmp_path)
    with pytest.raises(cr.CUEError):
        cr.resolve(other)
