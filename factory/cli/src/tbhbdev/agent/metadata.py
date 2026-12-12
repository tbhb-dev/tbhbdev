"""Store and retrieve private local run records."""

import json
import os
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

from tbhbdev.agent import runfiles
from tbhbdev.agent.decisions import runfiles_names as files
from tbhbdev.agent.launch.decisions.metadata import (
    check_name,
    parse_record,
    record_fields,
)
from tbhbdev.agent.model import Invalid
from tbhbdev.support import locks

if TYPE_CHECKING:
    from collections.abc import Generator

    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.agent.model import Settings


def directory() -> Path:
    return runfiles.state_home(Path.home()) / files.DIRECTORY


def metadata_path(name: str) -> Path:
    check_name(name)
    return directory() / f"{name}.json"


def save(run: Run) -> None:
    path = metadata_path(run.name)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    record = record_fields(run)
    with tempfile.NamedTemporaryFile(
        mode="w", dir=path.parent, delete_on_close=False
    ) as output:
        json.dump(record, output)
        output.write("\n")
        output.flush()
        # Publish a complete record without replacing another launch's claim.
        os.link(output.name, path)


def load(settings: Settings, name: str, *, archived: Path | None = None) -> Run:
    path = metadata_path(name) if archived is None else archived
    if archived is None:
        path.parent.chmod(0o700)
    try:
        return parse_record(settings, name, path.read_text())
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        message = f"{path}: invalid run metadata"
        raise Invalid(message) from exc


def lookup(settings: Settings, run_key: str) -> Run | None:
    """Find the current coordinator record under this run key."""
    try:
        return load(settings, run_key)
    except FileNotFoundError:
        return None


@contextmanager
def launch_lock() -> Generator[None]:
    """Hold the coordinator-side lock that orders duplicate checks and saves."""
    folder = directory()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    with locks.locked_path(
        folder / "launch.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
    ):
        yield


def archive_metadata(path: Path, stamp: str) -> None:
    trash = directory() / "trash" / stamp
    trash.mkdir(mode=0o700, parents=True)
    path.rename(trash / path.name)


def not_owner(run: Run) -> NoReturn:
    archive_metadata(metadata_path(run.name), datetime.now(UTC).isoformat())
    message = f"{run.name}: not owner"
    raise Invalid(message)
