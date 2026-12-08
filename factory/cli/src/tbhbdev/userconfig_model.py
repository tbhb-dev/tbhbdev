"""The values of the user's tbhbdev config, and the rules that check them.

Nothing here reads a file, the environment or the clock: each function takes
the text, mapping or value to check, so the loader in `tbhbdev.userconfig` owns
every read. Paths are kept as the text the config gave.
"""

import re
from dataclasses import dataclass
from json.encoder import encode_basestring
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Literal


TELEMETRY_EXPORT_KEYS = ("OTEL_EXPORTER_OTLP_ENDPOINT", "TBHB_TELEMETRY_ALLOW_HOSTS")


class ConfigError(Exception):
    """A required configuration value is missing or invalid."""


@dataclass(frozen=True)
class IssueConfig:
    writer: Literal["vault", "github"] | None
    store: str | None


@dataclass(frozen=True)
class TelemetryConfig:
    endpoint_override: str | None
    sources: dict[str, str]
    disabled: bool
    claude_config_dir: str | None


def parse_issue(env: Mapping[str, str]) -> IssueConfig:
    """Read the issue writer and store overrides from ENV."""
    writer = env.get("TBHBDEV_ISSUE_WRITER")
    if writer not in (None, "vault", "github"):
        message = "TBHBDEV_ISSUE_WRITER must be vault or github"
        raise ConfigError(message)
    store = env.get("TBHBDEV_ISSUE_STORE")
    if store is not None and not store.strip():
        message = "TBHBDEV_ISSUE_STORE must be a non-blank path"
        raise ConfigError(message)
    return IssueConfig(writer, store)


def parse_telemetry(env: Mapping[str, str]) -> TelemetryConfig:
    """Read the launch export settings from ENV, including the endpoint's source."""
    endpoint_key, hosts_key = TELEMETRY_EXPORT_KEYS
    fallback_key = "TBHB_TELEMETRY_ENDPOINT"
    endpoint = env.get(endpoint_key, "")
    fallback = env.get(fallback_key, "")
    override = fallback if not endpoint.strip() and fallback.strip() else None
    selected = (override or endpoint).strip()
    if selected:
        key = fallback_key if override else endpoint_key
        try:
            url = urlsplit(selected)
            valid = (
                url.scheme in {"http", "https"}
                and url.hostname is not None
                and url.port != 0
                and not any(character.isspace() for character in selected)
            )
        except ValueError:
            valid = False
        if not valid:
            message = f"{key} must be an HTTP or HTTPS URL"
            raise ConfigError(message)
    sources = {
        key: "environment"
        for key, value in (
            (endpoint_key, override or endpoint),
            (hosts_key, env.get(hosts_key)),
        )
        if value
    }
    disabled = env.get("OTEL_SDK_DISABLED", "").lower() == "true"
    return TelemetryConfig(
        override, sources, disabled, env.get("CLAUDE_CONFIG_DIR") or None
    )


def check_string(value: object, where: str, table: str, key: str) -> str:
    """VALUE, which the file WHERE gives for `[TABLE] KEY`, as a non-empty string."""
    if not isinstance(value, str) or not value:
        message = f"{where}: [{table}] {key} must be a non-empty string"
        raise ConfigError(message)
    return value


def check_strings(value: object, where: str, table: str, key: str) -> list[str]:
    """VALUE, which the file WHERE gives for `[TABLE] KEY`, as a list of strings."""
    entries: list[object] = value if isinstance(value, list) else []
    if not entries or not all(isinstance(e, str) and e for e in entries):
        message = f"{where}: [{table}] {key} must be a non-empty list of strings"
        raise ConfigError(message)
    return [str(e) for e in entries]


_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")


def _toml_string(text: str) -> str:
    # JSON's escapes are TOML's, except that TOML also refuses a raw DEL. This is
    # what json.dumps(text, ensure_ascii=False) returns for a string.
    escaped = encode_basestring(text)
    return escaped.replace("\x7f", "\\u007f")


def _toml_key(name: str) -> str:
    return name if _BARE_KEY.fullmatch(name) else _toml_string(name)


def _toml_value(value: object) -> str | None:
    if isinstance(value, str):
        return _toml_string(value)
    if isinstance(value, list):
        entries: list[object] = value
        if all(isinstance(e, str) for e in entries):
            return f"[{', '.join(_toml_string(str(e)) for e in entries)}]"
    return None


def render_toml(
    data: dict[str, object], table: str, key: str, value: list[str], where: str
) -> str:
    """The config text for DATA, parsed from the file WHERE, with [TABLE] KEY set.

    VALUE replaces any KEY the data has, or else follows the table's other
    keys. The text holds every other value as the data does.

    Raises:
        ConfigError: DATA holds a value outside a table or other than a string
            or a list of strings.
    """
    data.setdefault(table, {})
    lines: list[str] = []
    for name, section in data.items():
        if not isinstance(section, dict):
            message = f"{where}: {name} must be a table"
            raise ConfigError(message)
        values: dict[str, object] = section
        if name == table:
            values[key] = value
        lines += ["", f"[{_toml_key(name)}]"]
        for entry, item in values.items():
            text = _toml_value(item)
            if text is None:
                message = (
                    f"{where}: [{name}] {entry} must be a string or a list of strings"
                )
                raise ConfigError(message)
            lines.append(f"{_toml_key(entry)} = {text}")
    return "\n".join(lines[1:]) + "\n"
