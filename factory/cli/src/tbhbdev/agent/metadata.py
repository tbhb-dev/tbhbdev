"""Store and retrieve private local run records."""

import json
import os
import sys
import threading
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

from tbhbdev.agent import runfiles
from tbhbdev.agent.decisions import runfiles_names as files
from tbhbdev.agent.launch.decisions.metadata import (
    TerminalReceipt,
    check_name,
    parse_record,
    receipt_fields,
    record_fields,
    reduce_receipts,
    upgrades_receipt,
)
from tbhbdev.agent.model import NAME, Invalid
from tbhbdev.support import files as support_files
from tbhbdev.support import locks

if TYPE_CHECKING:
    from collections.abc import Generator

    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.agent.model import Settings


RECEIPTS = "receipts.jsonl"
RECEIPTS_LOCK = "receipts.lock"
# Holds one folder of ended runs' records per month. A run name has no dot, so
# no run's files share this path.
ENDED = "ended.d"


def directory() -> Path:
    return runfiles.state_home(Path.home()) / files.DIRECTORY


def metadata_path(name: str) -> Path:
    check_name(name)
    return directory() / f"{name}.json"


def find(name: str) -> Path:
    """The record of NAME in the run folder, or in the month folder it moved to."""
    path = metadata_path(name)
    if path.exists():
        return path
    return max((directory() / ENDED).glob(f"*/{name}.json"), default=path)


def records() -> list[os.DirEntry[str]]:
    """The records in the run folder, listed in full before any of them moves."""
    with os.scandir(directory()) as entries:
        return [
            entry
            for entry in entries
            if entry.name.endswith(".json")
            and NAME.fullmatch(entry.name.removesuffix(".json"))
        ]


def file_ended(ended: list[os.DirEntry[str]]) -> None:
    """Move the records of ENDED runs to the folders of the months that wrote them.

    The caller holds ``launch_lock``, so no launch reuses a name meanwhile.
    """
    folder = directory() / ENDED
    for entry in ended:
        month = folder / f"{datetime.fromtimestamp(entry.stat().st_mtime, UTC):%Y-%m}"
        month.mkdir(mode=0o700, parents=True, exist_ok=True)
        with suppress(FileNotFoundError):
            Path(entry).rename(month / entry.name)


def save(run: Run) -> None:
    path = metadata_path(run.name)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    record = record_fields(run)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as output:
        json.dump(record, output)
        output.write("\n")


def read_record(settings: Settings, path: Path) -> Run:
    """The run recorded at PATH, without its receipt."""
    try:
        return parse_record(settings, path.stem, path.read_text())
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        message = f"{path}: invalid run metadata"
        raise Invalid(message) from exc


def load(settings: Settings, name: str, *, archived: Path | None = None) -> Run:
    if archived is None:
        directory().chmod(0o700)
    run = read_record(settings, find(name) if archived is None else archived)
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
        if current is not None and not upgrades_receipt(current, receipt):
            return current
        runfiles.append_text(
            folder / RECEIPTS, json.dumps(receipt_fields(receipt)) + "\n"
        )
        return receipt


@contextmanager
def launch_lock(*, notice_after: float = 5) -> Generator[None]:
    """Hold the coordinator-side lock that orders duplicate checks and saves.

    A wait longer than NOTICE_AFTER seconds prints one line.
    """
    folder = directory()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    notice = threading.Timer(
        notice_after,
        print,
        ("waiting for launch.lock, which another launch holds",),
        {"file": sys.stderr},
    )
    notice.start()
    try:
        with locks.locked_path(
            folder / "launch.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
        ):
            notice.cancel()
            yield
    finally:
        notice.cancel()


def archive_metadata(path: Path, stamp: str) -> None:
    trash = directory() / "trash" / stamp
    trash.mkdir(mode=0o700, parents=True)
    path.rename(trash / path.name)


def not_owner(run: Run) -> NoReturn:
    archive_metadata(find(run.name), datetime.now(UTC).isoformat())
    message = f"{run.name}: not owner"
    raise Invalid(message)
