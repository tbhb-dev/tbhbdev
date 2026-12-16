# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# ruff: noqa: INP001
"""Reject GitHub closing references in a pull request and its commits."""

import html
import json
import os
import re
import subprocess  # nosec B404
from pathlib import Path

REPO = r"[a-z0-9][a-z0-9_-]*/[a-z0-9_.-]+"
ISSUE_PATH = rf"github\.com/{REPO}/issues/[0-9]+"
AUTOLINK_URL = rf"https?://(?:www\.)?{ISSUE_PATH}"
ISSUE_URL = rf"(?:https?://(?:www\.)?|www\.){ISSUE_PATH}"
CLOSING_REFERENCE = re.compile(
    r"\b(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?)(?:\s*:\s*|\s+)"
    rf"(?:{ISSUE_URL}\b|<{AUTOLINK_URL}(?:[/?#][^>\s]*)?>"
    rf"|(?:{REPO})?#[0-9]+\b|gh-[0-9]+\b)",
    re.IGNORECASE | re.ASCII,
)
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
BLOCKQUOTE_PREFIX = re.compile(r"^[ \t]*(?:>[ \t]?)+", re.MULTILINE)
INLINE_LINK = re.compile(
    r"\[[^\]]*\]\(\s*(?:<((?:https?://|www\.)[^>\s]+)>|"
    r"((?:https?://|www\.)[^\s)]+))"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)",
    re.IGNORECASE | re.ASCII,
)
REF_DEFINITION = re.compile(
    r"^ {0,3}\[([^\]]+)\]:[ \t]*(?:\r?\n[ \t]*)?"
    r"(?:<((?:https?://|www\.)[^>\s]+)>|((?:https?://|www\.)\S+))"
    r"(?:[ \t]+(?:\"[^\"]*\"|'[^']*'))?[ \t]*$",
    re.IGNORECASE | re.ASCII | re.MULTILINE,
)
REF_LINK = re.compile(r"\[([^\]]+)\](?:\[([^\]]*)\])?")
HTML_ANCHOR = re.compile(
    r"<a\b[^>]*\bhref\s*=\s*(?:\"((?:https?://|www\.)[^\"]+)\""
    r"|'((?:https?://|www\.)[^']+)'"
    r"|((?:https?://|www\.)[^\s>]+))[^>]*>.*?</a>",
    re.IGNORECASE | re.DOTALL | re.ASCII,
)
HTML_TAG = re.compile(r"</?[a-z][a-z0-9]*(?:\s[^>]*)?/?>", re.IGNORECASE)
MARKDOWN_EMPHASIS = re.compile(
    r"[*~]+|(?<![a-z0-9_])_+|_+(?![a-z0-9_])",
    re.IGNORECASE | re.ASCII,
)


def has_closing_reference(text: str) -> bool:
    """Return whether text contains a closing keyword and GitHub issue reference."""
    if CLOSING_REFERENCE.search(text):
        return True
    normalized = HTML_COMMENT.sub("", text)
    normalized = html.unescape(normalized)
    normalized = BLOCKQUOTE_PREFIX.sub("", normalized)
    normalized = INLINE_LINK.sub(r"\1\2", normalized)
    defs = {
        match.expand(r"\1").strip().lower(): match.expand(r"\2\3")
        for match in REF_DEFINITION.finditer(normalized)
    }
    normalized = REF_DEFINITION.sub("", normalized)

    def replace_ref(match: re.Match[str]) -> str:
        label = (match.expand(r"\2") or match.expand(r"\1")).strip().lower()
        return defs.get(label, match.group(0))

    normalized = REF_LINK.sub(replace_ref, normalized)
    normalized = HTML_ANCHOR.sub(r"\1\2\3", normalized)
    normalized = HTML_TAG.sub("", normalized)
    normalized = MARKDOWN_EMPHASIS.sub("", normalized)
    return bool(CLOSING_REFERENCE.search(normalized))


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
        if has_closing_reference(message):
            print(  # noqa: T201
                f"::error::{source}: remove the GitHub closing keyword "
                "before the issue reference"
            )
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
