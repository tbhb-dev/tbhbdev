lazy from pathlib import Path

import pytest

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


def no_mise(_name: str, **_kwargs: str) -> None:
    return None


def path_cue(name: str, **_kwargs: str) -> str | None:
    return "/path/bin/cue" if name == "cue" else None


def live_in(monkeypatch: pytest.MonkeyPatch, top: Path) -> None:
    """Make the module believe it lives in the checkout `top`."""
    source = top / "factory/cli/src/tbhbdev"
    source.mkdir(parents=True)
    monkeypatch.setattr(cr, "__file__", str(source / "cue_runtime.py"))


@pytest.fixture(autouse=True)
def pinned_data_dirs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "empty"))
    monkeypatch.setenv("MISE_DATA_DIR", str(tmp_path / "mise"))


def test_resolve_finds_the_cue_the_checkout_pins(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    live_in(monkeypatch, checkout(tmp_path, installed=True))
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
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    live_in(monkeypatch, checkout(tmp_path, installed=True))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert cr.resolve() == tmp_path / "mise/installs/cue" / PIN / "cue"


def test_resolve_falls_back_to_cue_on_path_when_the_pin_cannot_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    live_in(monkeypatch, checkout(tmp_path, installed=False))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("shutil.which", path_cue)
    assert cr.resolve() == Path("/path/bin/cue")


def test_resolve_refuses_with_one_message_when_cue_cannot_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    live_in(monkeypatch, checkout(tmp_path, installed=False))
    monkeypatch.setattr("shutil.which", no_mise)
    with pytest.raises(cr.CueError, match=rf"cue {PIN} .* is not installed"):
        cr.resolve()


def test_main_prints_the_resolved_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    live_in(monkeypatch, checkout(tmp_path, installed=True))
    assert cr.main(["path"], "tbhbdev cue") == 0
    assert capsys.readouterr().out == f"{tmp_path}/mise/installs/cue/{PIN}/cue\n"


def test_main_reports_a_refusal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    live_in(monkeypatch, checkout(tmp_path, installed=False))
    monkeypatch.setattr("shutil.which", no_mise)
    assert cr.main(["path"], "tbhbdev cue") == 1
    assert "is not installed" in capsys.readouterr().err


def test_main_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert cr.main([], "tbhbdev cue") == 2
    assert "usage" in capsys.readouterr().err
