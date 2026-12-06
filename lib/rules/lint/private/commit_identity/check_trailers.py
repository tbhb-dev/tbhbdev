# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Validate agent identity trailers in a complete commit message."""

import re
import sys
from datetime import UTC, datetime

KEY_GEN = "Generated-by"
KEY_ASSIST = "Assisted-by"
KEY_MERGE = "Merged-by"
CLAUDE = "claude"
CODEX = "codex"
ANTIGRAVITY = "antigravity"
SLUGS = {CLAUDE: "claude-code", CODEX: "codex", ANTIGRAVITY: "antigravity"}
PARTS = {"build", "stack-parent", "review-fix", "refinement"}
EFFORTS = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}
ATTR_ORDER = [
    "class",
    "command",
    "effort",
    "harness",
    "launch",
    "model",
    "part",
    "session",
    "started_at",
    "subagent",
    "surface",
    "variant",
    "version",
]
REQUIRED = {"LLM": ("harness", "model"), "tbhbdev": ("command", "version")}
HASH_RE = re.compile(r"sha-256-64:[0-9a-f]{16}")
LINE = re.compile(rf"^({KEY_GEN}|{KEY_ASSIST}|{KEY_MERGE}):\s*(.*)$")
SIGNOFF = re.compile(
    r"^(?:Signed-off-by|Co-authored-by)[ \t]*:", re.IGNORECASE | re.MULTILINE
)
PAIR = re.compile(r"[a-z_]+=[^\s;,]+")
STARTED_AT = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z"
)


def check_started_at(value: str, committer_time: int | None) -> str | None:
    """Validate a UTC instant and its optional committer-date bound."""
    match = STARTED_AT.fullmatch(value)
    if not match:
        return "bad started_at"
    try:
        started = datetime(*map(int, match.groups()), tzinfo=UTC).timestamp()
    except ValueError:
        return "bad started_at"
    if committer_time is not None and started > committer_time + 300:
        return "started_at is more than 300 seconds after the committer date"
    return None


def check_pair(pair: str, committer_time: int | None = None) -> str | None:
    """Why one ``key=value`` attribute is invalid, or None."""
    if not PAIR.fullmatch(pair):
        return f"bad attribute {pair!r}"
    key, _, value = pair.partition("=")
    problem = None
    if key not in ATTR_ORDER:
        print(f"::warning::unknown attribute {key}", file=sys.stderr)
    elif key == "effort" and value not in EFFORTS:
        problem = f"bad effort {value}"
    elif key == "part" and value not in PARTS:
        problem = f"bad part {value}"
    elif key in {"launch", "session", "subagent"} and not HASH_RE.fullmatch(value):
        problem = f"bad {key} hash"
    elif key == "started_at":
        problem = check_started_at(value, committer_time)
    elif key == "harness" and value.partition(":")[0] not in SLUGS.values():
        problem = f"unknown harness {value}"
    return problem


def check_blob(blob: str, kind: str, committer_time: int | None = None) -> str | None:
    """Why a trailer value's ``k=v;...`` attribute blob is invalid, or None."""
    pairs = blob.split(";")
    keys = [pair.partition("=")[0] for pair in pairs]
    problem = next(
        filter(None, (check_pair(pair, committer_time) for pair in pairs)), None
    )
    missing = [key for key in REQUIRED[kind] if key not in keys]
    if problem is None and missing:
        problem = f"{missing[0]} required"
    elif problem is None and (keys != sorted(keys) or len(set(keys)) != len(keys)):
        problem = "attributes out of order or duplicated"
    return problem


def check_value(
    value: str, committer_time: int | None = None, *, tool: bool = True
) -> str | None:
    """Why a trailer value is invalid under the grammar, or None.

    ``tool`` admits the ``tbhbdev`` value alongside ``LLM``.
    """
    tokens = value.split()
    blobs = [t for t in tokens[1:] if "=" in t]
    if not tokens or tokens[0] not in (REQUIRED if tool else ("LLM",)):
        return "must start with literal LLM"
    if len(blobs) != 1:
        return "need exactly one attribute blob"
    return check_blob(blobs[0], tokens[0], committer_time)


def check_message(
    text: str, committer_time: int | None = None, *, merge: bool = False
) -> list[str]:
    """Every problem in a commit message's LLM trailers."""
    errs: list[str] = []
    keys_seen: set[str] = set()
    for line in text.splitlines():
        match = LINE.match(line)
        if not match:
            continue
        key, value = match.groups()
        problem = check_value(value, committer_time, tool=key != KEY_MERGE)
        if problem:
            errs.append(f"{line}: {problem}")
        if key == KEY_GEN and KEY_ASSIST in keys_seen:
            errs.append(f"{line}: Generated-by must come before Assisted-by")
        if key == KEY_MERGE and not merge:
            errs.append(f"{line}: Merged-by is valid only on merge commits")
        if key in (KEY_GEN, KEY_ASSIST) and KEY_MERGE in keys_seen:
            errs.append(
                f"{line}: Merged-by must come after Generated-by and Assisted-by"
            )
        keys_seen.add(key)
    return errs


def check_agent_message(
    text: str, committer_time: int | None = None, *, merge: bool = False
) -> list[str]:
    """Every trailer problem for a commit with an agent author or committer."""
    problems = check_message(text, committer_time, merge=merge)
    if not any(
        (match := LINE.match(line)) and match[1] in (KEY_GEN, KEY_ASSIST)
        for line in text.splitlines()
    ):
        problems.append("missing Generated-by or Assisted-by trailer")
    for match in SIGNOFF.finditer(text):
        line = text[match.start() :].splitlines()[0]
        problems.append(
            f"{line}: Signed-off-by and Co-authored-by are forbidden for agent commits"
        )
    return problems


def main(committer_time: int | None = None, *, merge: bool = False) -> int:
    """Print one problem per line for the message on stdin."""
    problems = check_agent_message(sys.stdin.read(), committer_time, merge=merge)
    for problem in problems:
        print(problem)
    return int(bool(problems))


def cli(args: list[str]) -> int:
    """Read the optional merge flag and committer date before reading stdin."""
    merge = "--merge" in args
    if merge:
        args = args.copy()
        args.remove("--merge")
    if len(args) > 1:
        print("expected at most one committer date argument")
        return 1
    committer_time = None
    if args:
        try:
            committer_time = int(args[0])
        except ValueError:
            print(f"bad committer date argument: {args[0]!r}")
            return 1
    return main(committer_time, merge=merge)


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))
