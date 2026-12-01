# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""The one route for merge-queue writes: gh, then a ledger entry.

Every write the merge verbs make goes through ``gh_write``, which resolves gh
the same way for each verb and, when gh succeeds, appends one line to
``<user store>/merge-writes.jsonl``: when, which verb, which pull request and
the reason, if the verb takes one.
A bypass merge goes through ``bypass_row`` instead: it writes the audit row to
``bypass-merges.jsonl`` and a ``bypass-merge`` line to that ledger.
"""

import json
import os
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from tbhbdev.identity.storage import locked, user_store
from tbhbdev.pull_request.tools import GH, find_tool, run

if TYPE_CHECKING:
    import subprocess  # nosec B404
    from collections.abc import Sequence

LEDGER = "merge-writes.jsonl"
BYPASS_LEDGER = "bypass-merges.jsonl"


def gh_write(
    verb: str,
    pull: tuple[str, int],
    argv: Sequence[str],
    *,
    stdin: str = "",
    reason: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a gh write on ``(repository, number)``; record it when it succeeds."""
    done = run([find_tool(GH), *argv], stdin=stdin)
    if done.returncode == 0:
        entry: dict[str, object] = {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "verb": verb,
            "repo": pull[0],
            "pr": pull[1],
            "reason": reason,
        }
        try:
            record(entry)
        except OSError as exc:
            print(f"warning: the write ledger was not updated: {exc}", file=sys.stderr)
    return done


def record(entry: dict[str, object], name: str = LEDGER) -> None:
    """Append one entry to the private ledger."""
    store = user_store()
    with locked(store, "merge-writes.lock"):
        fd = os.open(store / name, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as handle:
            handle.write(json.dumps(entry) + "\n")


def bypass_row(row: dict[str, object]) -> None:
    """Append one bypass audit row, and its ``bypass-merge`` entry in the ledger.

    Raises:
        OSError: A file can't be written; the caller decides what that stops.
    """
    at = datetime.now(UTC).isoformat(timespec="seconds")
    record({"at": at, **row}, BYPASS_LEDGER)
    record({
        "at": at,
        "verb": "bypass-merge",
        "repo": row["repo"],
        "pr": row["pr"],
        "reason": row["result"],
    })  # fmt: skip
