# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Versioned key-value state store protocol and errors."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from tbhbdev.support.json import JSON


class StaleVersionError(Exception):
    """Raised when saving state with an outdated expected version."""

    def __init__(self, key: str, *, expected: int, actual: int) -> None:
        self.key = key
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"stale version for {key!r}: expected {expected}, found {actual}"
        )


@dataclass(frozen=True)
class StateRecord:
    """A versioned JSON state record."""

    version: int
    data: JSON


class StateStore(Protocol):
    """Optimistically versioned state store."""

    def load(self, key: str) -> StateRecord | None: ...

    def save(
        self, key: str, data: JSON, *, expected_version: int = 0
    ) -> StateRecord: ...


def next_version(key: str, current: StateRecord | None, expected_version: int) -> int:
    """Return the next version or raise StaleVersionError on mismatch."""
    actual = 0 if current is None else current.version
    if actual != expected_version:
        raise StaleVersionError(key, expected=expected_version, actual=actual)
    return actual + 1
