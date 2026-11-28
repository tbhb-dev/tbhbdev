"""The config table that parsing walks, and the duration parse it uses.

A `Table` is one parsed config table with its label, so an error names the key as
`[agent.sandbox] audit_dir must be ...`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import NoReturn

from tbhbdev.alpha.agent.model import Invalid

_DURATION = re.compile(r"([0-9]+)([smh]?)")
_UNIT_SECONDS = {"": 1, "s": 1, "m": 60, "h": 3600}
_MAX_SECONDS = 7 * 24 * 3600
_REFERENCE_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_SIGNING_REFERENCE = re.compile(
    rf"{_REFERENCE_PART.pattern}/{_REFERENCE_PART.pattern}/"
    r"[A-Za-z0-9](?:[A-Za-z0-9._ -]*[A-Za-z0-9._-])?\?ssh-format=openssh"
)
_REFERENCE_PARTS = 3


def parse_duration(value: object) -> int | None:
    """The seconds in VALUE, or None when it isn't a duration of 1 s to 7 days.

    VALUE is bare seconds, as an integer or a string, or a string such as
    `900s`, `15m` or `1h`.
    """
    if type(value) is int:
        return value if 0 < value <= _MAX_SECONDS else None
    if not isinstance(value, str):
        return None
    found = _DURATION.fullmatch(value)
    if found is None:
        return None
    seconds = int(found[1]) * _UNIT_SECONDS[found[2]]
    return seconds if 0 < seconds <= _MAX_SECONDS else None


@dataclass(frozen=True)
class Table:
    """One config table and its label, as `[agent.sandbox]`."""

    label: str
    values: dict[str, object]

    def fail(self, key: str, why: str) -> NoReturn:
        message = f"{self.label} {key} {why}"
        raise Invalid(message)

    def only(self, *keys: str) -> None:
        unknown = self.values.keys() - set(keys)
        if unknown:
            self.fail(", ".join(sorted(unknown)), "not recognized")

    def value(self, key: str) -> object:
        if key not in self.values:
            self.fail(key, "is required")
        return self.values[key]

    def table(self, key: str) -> Table:
        value = self.value(key)
        if not isinstance(value, dict):
            self.fail(key, "must be a table")
        values: dict[str, object] = value
        return Table(f"{self.label.removesuffix(']')}.{key}]", values)

    def text(self, key: str) -> str:
        value = self.value(key)
        if not isinstance(value, str) or not value.strip():
            self.fail(key, "must be a non-blank string")
        return value

    def path(self, key: str) -> str:
        value = self.text(key)
        if _bad_path(value):
            self.fail(key, "must not contain a NUL or '..' part")
        return value

    def strings(self, key: str) -> tuple[str, ...]:
        value = self.value(key)
        entries: list[object] = value if isinstance(value, list) else []
        if not entries or not all(isinstance(e, str) and e.strip() for e in entries):
            self.fail(key, "must be a non-empty list of non-blank strings")
        return tuple(str(e) for e in entries)

    def paths(self, key: str) -> tuple[str, ...]:
        entries = self.strings(key)
        if any(_bad_path(e) for e in entries):
            self.fail(key, "must not contain a NUL or '..' part")
        return entries

    def integer(self, key: str) -> int:
        value = self.value(key)
        if type(value) is not int or value <= 0:
            self.fail(key, "must be a positive integer")
        return value

    def nonnegative(self, key: str, default: int) -> int:
        value = self.values.get(key, default)
        if type(value) is not int or value < 0:
            self.fail(key, "must be a non-negative integer")
        return value

    def duration(self, key: str) -> int:
        seconds = parse_duration(self.value(key))
        if seconds is None:
            why = "must be bare seconds or a number ending in s, m or h, up to 7 days"
            self.fail(key, why)
        return seconds

    def flag(self, key: str, *, default: bool) -> bool:
        value = self.values.get(key, default)
        if not isinstance(value, bool):
            self.fail(key, "must be true or false")
        return value

    def reference(self, key: str) -> str:
        value = self.value(key)
        if key == "signing" and isinstance(value, str) and value.startswith("/"):
            return self.path(key)
        parts = value.split("/") if isinstance(value, str) else []
        if (
            key == "signing"
            and isinstance(value, str)
            and _SIGNING_REFERENCE.fullmatch(value)
            and ".." not in parts[2]
        ):
            return value
        if len(parts) != _REFERENCE_PARTS or not all(
            _REFERENCE_PART.fullmatch(p) for p in parts
        ):
            self.fail(key, "must be a vault/item/field reference")
        return str(value)

    def choice[E: StrEnum](self, key: str, kind: type[E]) -> E:
        value = self.value(key)
        members = {member.value: member for member in kind}
        if not isinstance(value, str) or value not in members:
            self.fail(key, f"must be one of {', '.join(members)}")
        return members[value]


def _bad_path(text: str) -> bool:
    return "\x00" in text or ".." in text.split("/")
