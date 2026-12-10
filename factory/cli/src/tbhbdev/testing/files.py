"""Read the files tests and fakes leave behind."""

import json
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbdev.support.json import Json


def read_jsonl(path: Path) -> list[Json]:
    """Return the object on each line of PATH, or `[]` when PATH is missing."""
    if not path.exists():
        return []
    return [cast("Json", json.loads(line)) for line in path.read_text().splitlines()]
