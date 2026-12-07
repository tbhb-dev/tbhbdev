"""Tests for tbhbdev.config.loader base directory resolution."""

lazy from pathlib import Path

import pytest

from tbhbdev.config.loader import BaseDirs, load_base_dirs


@pytest.mark.parametrize(
    ("var", "attr", "default_parts"),
    [
        ("XDG_CONFIG_HOME", "config_home", (".config",)),
        ("XDG_STATE_HOME", "state_home", (".local", "state")),
        ("XDG_DATA_HOME", "data_home", (".local", "share")),
        ("XDG_CACHE_HOME", "cache_home", (".cache",)),
    ],
)
@pytest.mark.parametrize("value", [None, "", "relative/path", "absolute"])
def test_load_base_dirs_resolves_each_xdg_var(
    tmp_path: Path,
    var: str,
    attr: str,
    default_parts: tuple[str, ...],
    value: str | None,
) -> None:
    home = tmp_path / "home"
    env: dict[str, str] = {}
    if value == "absolute":
        abs_dir = tmp_path / "custom" / attr
        env[var] = str(abs_dir)
        expected = abs_dir
    else:
        if value is not None:
            env[var] = value
        expected = home.joinpath(*default_parts)

    dirs = load_base_dirs(env=env, home=home)
    assert isinstance(dirs, BaseDirs)
    assert dirs.home == home
    assert getattr(dirs, attr) == expected


def test_load_base_dirs_defaults_to_os_environ_and_path_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    custom_state = tmp_path / "state"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(custom_state))
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative/config")
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)

    dirs = load_base_dirs()
    assert dirs.home == home
    assert dirs.state_home == custom_state
    assert dirs.config_home == home / ".config"
    assert dirs.data_home == home / ".local" / "share"
    assert dirs.cache_home == home / ".cache"
