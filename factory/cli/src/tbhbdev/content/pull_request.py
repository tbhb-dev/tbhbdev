"""Vet normalized pull request records with the packaged CUE schema."""

import json
import re
from importlib.resources import as_file, files
from typing import TYPE_CHECKING

from tbhbdev.support.process import Outcome, run

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbdev.support.json import JSON

type Refusal = tuple[tuple[str, ...], str]

_ERROR = re.compile(r'^((?:"(?:[^"\\]|\\.)*"|[^\s":])+): (.+?):?$')
_KEY = re.compile(r'"(?:[^"\\]|\\.)*"|[^.]+')


def _path(text: str) -> tuple[str, ...]:
    return tuple(
        json.loads(key) if key.startswith('"') else key for key in _KEY.findall(text)
    )


def vet(record: JSON, cue: Path) -> list[Refusal]:
    """Return the field path and message of each refusal of a record.

    ``cue`` is the pinned evaluator the caller resolved.

    Raises:
        SystemExit: The evaluator or the schema is unavailable, or cue timed out.
    """
    try:
        with as_file(files("tbhbdev").joinpath("schemas")) as schemas:
            # Fixed schema name and pinned executable. The record goes on stdin.
            done = run(
                [
                    str(cue),
                    "vet",
                    "--all-errors",
                    "-c",
                    "-d",
                    "#PRDraft",
                    "pull-request.cue",
                    "json:",
                    "-",
                ],
                timeout=10,
                stdin=json.dumps(record).encode("utf-8"),
                cwd=schemas,
            )
    except OSError as exc:
        message = f"pull request validation could not run: {exc}"
        raise SystemExit(message) from exc
    if done.outcome in {Outcome.TIMED_OUT, Outcome.MISSING}:
        message = f"pull request validation could not run: cue {done.outcome.name}"
        raise SystemExit(message)
    if done.ok:
        return []
    errors = [
        found
        for line in done.stderr.decode("utf-8", errors="replace").splitlines()
        if not line[:1].isspace() and (found := _ERROR.fullmatch(line))
    ]
    if not errors:
        message = "pull request validation could not run: cue refused the schema"
        raise SystemExit(message)
    return [(_path(found[1]), found[2]) for found in errors]
