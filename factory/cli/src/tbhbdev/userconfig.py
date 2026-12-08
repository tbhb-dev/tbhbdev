"""The user's tbhbdev config: the values of one deployment, from one file.

The file is `tbhbdev/config.toml` in `$XDG_CONFIG_HOME`, which defaults to
`.config` in the home directory. It holds the 1Password account, Connect
endpoints, and settings for individual commands. A required file, key or
value that is missing causes an error that names the file and the `[table] key`.

The file is read when a value is first needed, so a command that needs none,
such as `--help`, works without it. `render` writes the file back out with one
value set. The operator's host tooling installs the config on each agent host.

The optional `[harness]` table configures the user-level Claude Code hooks that
`tbhbdev install` writes. Every key is a string or a list of strings,
since `render` keeps nothing else. A missing file, table or key is not an error
for these hooks: checks that need a setting do nothing without it. The sign-off
check runs without configuration.

    rule          text `tbhbdev state-guard` prints at session start
    hosts         `["name=role", ...]`, which `tbhbdev session-context` lists;
                  a name alone, with no `=`, has no role
"""

import os
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from tbhbdev.support.base_dirs import load_base_dirs
from tbhbdev.userconfig_model import (
    TELEMETRY_EXPORT_KEYS,
    ConfigError,
    IssueConfig,
    TelemetryConfig,
    check_string,
    check_strings,
    parse_issue,
    parse_telemetry,
    render_toml,
)

__all__ = ["TELEMETRY_EXPORT_KEYS", "ConfigError"]


def load_issue() -> IssueConfig:
    """Read the issue writer and store overrides."""
    return parse_issue(os.environ)


def issue_journal_path() -> Path:
    """Read the journal override, defaulting to the user cache directory."""
    if root := os.environ.get("TBHBDEV_ISSUE_JOURNAL"):
        return Path(root)
    return load_base_dirs().cache_home / "tbhb" / "issue-journal"


def _is_http_url(text: str) -> bool:
    """Whether TEXT is an HTTP or HTTPS URL with a host and a usable port."""
    try:
        url = urlsplit(text)
        return (
            url.scheme in {"http", "https"}
            and url.hostname is not None
            and url.port != 0
            and not any(character.isspace() for character in text)
        )
    except ValueError:
        return False


def load_telemetry() -> TelemetryConfig:
    """Read the launch export settings, including the selected endpoint's source."""
    return parse_telemetry(os.environ, _is_http_url)


def set_telemetry_export_value(key: str, value: str) -> None:
    """Pass a resolved export setting to the SDK, which reads process variables."""
    os.environ[key] = value


def path() -> Path:
    """The config file in `$XDG_CONFIG_HOME`, or in `.config` under `$HOME`.

    An empty `XDG_CONFIG_HOME` counts as unset, as in the shell's `:-`.
    """
    return load_base_dirs().config_home / "tbhbdev" / "config.toml"


def _load(wanted: str) -> dict[str, object]:
    """The parsed file, which is read for WANTED, such as `[table] key`."""
    where = path()
    try:
        text = where.read_bytes().decode()
    except FileNotFoundError as exc:
        message = f"{where} doesn't exist; create it and set {wanted}"
        raise ConfigError(message) from exc
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        message = f"cannot parse {where}: {exc}"
        raise ConfigError(message) from exc


def _value(table: str, key: str) -> object:
    where = path()
    section = _load(f"[{table}] {key}").get(table)
    value = section.get(key) if isinstance(section, dict) else None
    if value is None:
        message = f"{where} sets no [{table}] {key}"
        raise ConfigError(message)
    return value


def table(name: str) -> dict[str, object] | None:
    """The config's [NAME] table, or None when the file has none.

    Raises:
        ConfigError: The file is missing or isn't TOML, or NAME isn't a table.
    """
    section = _load(f"[{name}]").get(name)
    if section is None:
        return None
    if not isinstance(section, dict):
        message = f"{path()}: {name} must be a table"
        raise ConfigError(message)
    values: dict[str, object] = section
    return values


def string(table: str, key: str) -> str:
    """KEY in the config's [TABLE], a non-empty string.

    Raises:
        ConfigError: The file or KEY is missing, or KEY isn't such a string.
    """
    return check_string(_value(table, key), str(path()), table, key)


def optional_table(name: str) -> dict[str, object] | None:
    """The config's [NAME] table, or None when the file or the table is missing.

    Raises:
        ConfigError: The file isn't TOML, or NAME isn't a table.
    """
    return table(name) if path().exists() else None


def optional_string(table: str, key: str) -> str | None:
    """KEY in the config's [TABLE], or None when the file, table or key is missing.

    Raises:
        ConfigError: KEY isn't a non-empty string.
    """
    return string(table, key) if _present(table, key) else None


def optional_strings(table: str, key: str) -> list[str] | None:
    """KEY in the config's [TABLE], or None when the file, table or key is missing.

    Raises:
        ConfigError: KEY isn't a non-empty list of non-empty strings.
    """
    return strings(table, key) if _present(table, key) else None


def _present(name: str, key: str) -> bool:
    section = optional_table(name)
    return section is not None and key in section


def strings(table: str, key: str) -> list[str]:
    """KEY in the config's [TABLE], a non-empty list of non-empty strings.

    Raises:
        ConfigError: The file or KEY is missing, or KEY isn't such a list.
    """
    return check_strings(_value(table, key), str(path()), table, key)


def render(table: str, key: str, value: list[str]) -> str:
    """The config file's text with [TABLE] KEY set to VALUE.

    VALUE replaces any KEY the file has, or else follows the table's other
    keys. The text holds every other value as the file does, but not its
    comments or layout.

    Raises:
        ConfigError: The file is missing or isn't TOML, or holds a value
            outside a table or other than a string or a list of strings.
    """
    data = _load(f"[{table}] {key}")
    return render_toml(data, table, key, value, str(path()))
