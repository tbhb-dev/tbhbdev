# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# ruff: noqa: INP001
"""Reject GitHub closing references in a pull request and its commits."""

import json
import os
import re
import subprocess  # nosec B404
from pathlib import Path

REPO = r"[a-z0-9][a-z0-9-]*/[a-z0-9_.-]+"
ISSUE_URL = rf"https?://(?:www\.)?github\.com/{REPO}/issues/[0-9]+"
CLOSING_REFERENCE = re.compile(
    r"\b(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?)(?:\s*:\s*|\s+)"
    rf"(?:{ISSUE_URL}\b|<{ISSUE_URL}(?:[/?#][^>\s]*)?>"
    rf"|(?:{REPO})?#[0-9]+\b|gh-[0-9]+\b)",
    re.IGNORECASE | re.ASCII,
)


def main() -> int:
    event = Path(os.environ["GITHUB_EVENT_PATH"])
    pr = json.loads(event.read_text(encoding="utf-8"))["pull_request"]
    revisions = f"{pr['base']['sha']}..{pr['head']['sha']}"
    log = subprocess.check_output(  # noqa: S603  # nosec B603, B607
        [  # noqa: S607
            "git",
            "log",
            "-z",
            "--format=%H%x00%B",
            "--encoding=UTF-8",
            "--end-of-options",
            revisions,
            "--",
        ],
        encoding="utf-8",
        errors="replace",
    )
    fields = iter(log.split("\0")[:-1])
    sources: list[tuple[str, str]] = [
        ("pull request title", pr["title"]),
        ("pull request body", pr["body"] or ""),
    ]
    sources.extend(
        (f"commit {sha}", message) for sha, message in zip(fields, fields, strict=True)
    )
    failed = False
    for source, message in sources:
        if CLOSING_REFERENCE.search(message):
            print(  # noqa: T201
                f"::error::{source}: remove the GitHub closing keyword "
                "before the issue reference"
            )
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
