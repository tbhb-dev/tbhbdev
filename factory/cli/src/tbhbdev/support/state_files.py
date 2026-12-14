# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""File-backed versioned JSON state store."""

import os
import re
from typing import TYPE_CHECKING

from tbhbdev.support import files, locks
from tbhbdev.support.json import as_dict, from_json, to_json
from tbhbdev.support.state_store import StateRecord, next_version

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbdev.support.json import JSON

_KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _validate_key(key: str) -> None:
    if not _KEY_PATTERN.fullmatch(key) or ".." in key:
        msg = f"invalid state key: {key!r}"
        raise ValueError(msg)


def _decode(key: str, text: str) -> StateRecord:
    record = as_dict(from_json(text))
    if record is None:
        msg = f"invalid state record for {key!r}: expected object"
        raise ValueError(msg)
    version = record.get("version")
    data = as_dict(record.get("data"))
    if (
        not isinstance(version, int)
        or isinstance(version, bool)
        or version < 1
        or data is None
    ):
        msg = f"invalid state fields for {key!r}"
        raise ValueError(msg)
    return StateRecord(version=version, data=data)


class FileStateStore:
    """Atomic, file-locked JSON state store under a directory root."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def _data_path(self, key: str) -> Path:
        return self._root / f"{key}.json"

    def load(self, key: str) -> StateRecord | None:
        """Load the state record for KEY, or None when absent."""
        _validate_key(key)
        text = files.read_text(self._data_path(key))
        if text is None:
            return None
        return _decode(key, text)

    def save(self, key: str, data: JSON, *, expected_version: int = 0) -> StateRecord:
        """Save DATA for KEY when its current version equals EXPECTED_VERSION."""
        _validate_key(key)
        self._root.mkdir(parents=True, exist_ok=True)
        lock_path = self._root / f".{key}.lock"
        with locks.locked_path(lock_path, os.O_CREAT | os.O_RDWR, 0o600):
            version = next_version(key, self.load(key), expected_version)
            files.write_atomic(
                self._data_path(key),
                to_json({"version": version, "data": data}),
            )
            return StateRecord(version=version, data=dict(data))
