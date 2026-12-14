# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""In-memory fake for ``tbhbdev.support.state_store.StateStore``."""

import copy
from typing import TYPE_CHECKING

from tbhbdev.support.state_store import StateRecord, next_version

if TYPE_CHECKING:
    from tbhbdev.support.json import JSON


class FakeStateStore:
    """In-memory ``StateStore`` that deep-copies stored records."""

    def __init__(self) -> None:
        self._records: dict[str, StateRecord] = {}

    def load(self, key: str) -> StateRecord | None:
        record = self._records.get(key)
        if record is None:
            return None
        return StateRecord(version=record.version, data=copy.deepcopy(record.data))

    def save(self, key: str, data: JSON, *, expected_version: int = 0) -> StateRecord:
        version = next_version(key, self._records.get(key), expected_version)
        stored = StateRecord(version=version, data=copy.deepcopy(data))
        self._records[key] = stored
        return StateRecord(version=version, data=copy.deepcopy(stored.data))
