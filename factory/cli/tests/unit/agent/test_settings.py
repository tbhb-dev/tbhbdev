"""Agent settings load from a config file under a temporary home."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev import userconfig
from tbhbdev.agent import model, settings
from tbhbdev.testing.builders.agent_config import EXAMPLE

if TYPE_CHECKING:
    from pathlib import Path


def test_loads_the_example_from_the_home_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "example-home"
    (home / ".config" / "tbhbdev").mkdir(parents=True)
    (home / ".config" / "tbhbdev" / "config.toml").write_text(EXAMPLE)
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setenv("HOME", str(home))
    loaded = settings.load()
    assert type(loaded).__module__ == "tbhbdev.config.model"
    assert loaded.launch_wait_seconds == 120
    assert loaded.agy_timeout_seconds == 900
    assert loaded.codex == model.Codex(model.WebSearch.LIVE, model.WebSearch.CACHED)
    assert [h.name for h in loaded.hosts] == ["example-linux", "example-macos"]
    assert loaded.claude.default_profile == "primary"
    assert (
        loaded.credentials[0].reviews_app_pem == "example-vault/example-app/private_key"
    )


def test_missing_file_names_the_config(config_file: Path) -> None:
    with pytest.raises(userconfig.ConfigError) as caught:
        settings.load()
    assert str(caught.value) == (
        f"{config_file}: config cannot be read: "
        f"{config_file} doesn't exist; create it and set [agent]"
    )


def test_bad_table_names_the_config(config_file: Path) -> None:
    config_file.write_text('agent = "invalid"\n')
    with pytest.raises(userconfig.ConfigError) as caught:
        settings.load()
    assert str(caught.value) == (
        f"{config_file}: config cannot be read: {config_file}: agent must be a table"
    )


@pytest.mark.parametrize("text", [b"[agent", b"\xff"])
def test_invalid_file_is_a_configuration_error(config_file: Path, text: bytes) -> None:
    config_file.write_bytes(text)
    with pytest.raises(userconfig.ConfigError) as caught:
        settings.load()
    assert str(caught.value).startswith(f"{config_file}: config cannot be read: ")


def test_unreadable_file_is_a_configuration_error(config_file: Path) -> None:
    config_file.mkdir()
    with pytest.raises(userconfig.ConfigError) as caught:
        settings.load()
    assert str(caught.value).startswith(f"{config_file}: config cannot be read: ")


def test_absent_table_is_an_error(config_file: Path) -> None:
    config_file.write_text('[loop]\nhosts = ["x"]\n')
    with pytest.raises(userconfig.ConfigError) as caught:
        settings.load()
    assert str(caught.value) == f"{config_file}: [agent] table is required"


def test_invalid_setting_names_the_file_table_and_key(config_file: Path) -> None:
    config_file.write_text(
        EXAMPLE.replace('audit_dir = ".local/state/example-audit"\n', "")
    )
    with pytest.raises(userconfig.ConfigError) as caught:
        settings.load()
    assert str(caught.value) == f"{config_file}: [agent.sandbox] audit_dir is required"


def test_unknown_key_names_the_full_table_path(config_file: Path) -> None:
    config_file.write_text(
        EXAMPLE.replace('shell = "bash"\n', 'shell = "bash"\ncredentials = "connect"\n')
    )
    with pytest.raises(userconfig.ConfigError) as caught:
        settings.load()
    assert (
        str(caught.value) == f"{config_file}: [[agent.host]] credentials not recognized"
    )


def test_loading_reads_only_the_config(config_file: Path, tmp_path: Path) -> None:
    config_file.write_text(EXAMPLE)
    before = sorted(p.name for p in tmp_path.iterdir())
    settings.load()
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_a_relative_worker_path_names_the_config(config_file: Path) -> None:
    config_file.write_text(EXAMPLE + '\n[agent.worker]\npath = "bin/worker"\n')
    with pytest.raises(userconfig.ConfigError) as caught:
        settings.load()
    assert str(caught.value) == (
        f"{config_file}: [agent.worker] path must be an absolute path"
    )


def test_the_worker_path_loads_from_the_config(config_file: Path) -> None:
    config_file.write_text(EXAMPLE + '\n[agent.worker]\npath = "/opt/worker"\n')
    assert settings.load().worker_path == "/opt/worker"
    config_file.write_text(EXAMPLE)
    assert settings.load().worker_path is None


def test_bazel_base_min_age_days_loads_optional_setting(config_file: Path) -> None:
    assert settings.bazel_base_min_age_days() == 2
    config_file.write_text(EXAMPLE)
    assert settings.load().bazel_base_min_age_days == 2
    assert settings.bazel_base_min_age_days() == 2
    config_file.write_text(
        EXAMPLE.replace("[agent]\n", "[agent]\nbazel_base_min_age_days = 4\n")
    )
    assert settings.load().bazel_base_min_age_days == 4
    assert settings.bazel_base_min_age_days() == 4
