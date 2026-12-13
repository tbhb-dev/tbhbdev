"""Store and retrieve private local run records."""

import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

from tbhbdev.agent import runfiles
from tbhbdev.agent.decisions import runfiles_names as files
from tbhbdev.agent.launch.decisions.metadata import (
    Outcome,
    TerminalReceipt,
    check_name,
    parse_record,
    receipt_fields,
    record_fields,
    reduce_receipts,
)
from tbhbdev.agent.model import Invalid
from tbhbdev.support import files as support_files
from tbhbdev.support import locks

if TYPE_CHECKING:
    from collections.abc import Generator

    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.agent.model import Settings


RECEIPTS = "receipts.jsonl"
RECEIPTS_LOCK = "receipts.lock"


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
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as output:
        json.dump(record, output)
        output.write("\n")


def load(settings: Settings, name: str, *, archived: Path | None = None) -> Run:
    path = metadata_path(name) if archived is None else archived
    if archived is None:
        path.parent.chmod(0o700)
    try:
        run = parse_record(settings, name, path.read_text())
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        message = f"{path}: invalid run metadata"
        raise Invalid(message) from exc
    if run.run_id is not None and (directory() / RECEIPTS).exists():
        with runfiles.locked(directory() / RECEIPTS_LOCK):
            run.receipt = _read_receipts(directory()).get(run.run_id)
    return run


def _read_receipts(folder: Path) -> dict[str, TerminalReceipt]:
    text = support_files.read_text(folder / RECEIPTS)
    return reduce_receipts(text) if text is not None else {}


def append_receipt(receipt: TerminalReceipt) -> TerminalReceipt:
    folder = runfiles.private_dir(directory())
    with runfiles.locked(folder / RECEIPTS_LOCK):
        current = _read_receipts(folder).get(receipt.run_id)
        if current is not None and (
            current.outcome is not Outcome.UNKNOWN or current == receipt
        ):
            return current
        runfiles.append_text(
            folder / RECEIPTS, json.dumps(receipt_fields(receipt)) + "\n"
        )
        return receipt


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
