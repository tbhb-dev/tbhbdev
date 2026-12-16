"""Record each build's arm when it starts and join builds into the outcome ledger.

Use ``assign`` before launch to choose the arm from the issue key. Once the
build starts, call ``start`` with the same key and pass ``--ran`` if it ran on
a fallback arm. Run ``join`` nightly, querying GitHub or reading ``--pulls``.
"""

import argparse
import json
import os
import re
import sys
from dataclasses import replace
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, cast

from tbhbdev.build_launch import arm, outcome
from tbhbdev.support import files, locks
from tbhbdev.support.github.graphql import graphql
from tbhbdev.support.tools import gh

if TYPE_CHECKING:
    from collections.abc import Iterable

    from tbhbdev.support.github.graphql import Transport
    from tbhbdev.support.json import JSON

_BATCH_SIZE = 25
_BLOCK_PRIORITIES = frozenset({"P0", "P1"})
_RUN_TRAILER = re.compile(r"^Generated-by:.*\brun=([^;\s]+)", re.MULTILINE)
_INLINE_SUMMARY = re.compile(r"^Inline findings:[ \t]+\d+[ \t]+\(([^)]+)\)\.")
_INLINE_PAIR = re.compile(r"\b(P[0-3])[ \t]+[a-z]+[ \t]+(\d+)\b")
_BULLET_FINDING = re.compile(r"^[ \t]*[-+*][ \t]+F[1-8]:[ \t]+(P[0-3])\b")
_PR_FIELDS = (
    "state "
    "author { login } "
    "commits(first: 100) { nodes { commit { messageBody parents { totalCount } } } } "
    "reviews(first: 100) { nodes { state body author { login } } }"
)


def _severity(priority: str) -> str:
    return outcome.BLOCK if priority in _BLOCK_PRIORITIES else priority


def _review_severities(body: str) -> tuple[str, ...]:
    found: list[str] = []
    in_findings = False
    for line in body.splitlines():
        if line.startswith("## "):
            in_findings = line.strip() == "## Findings"
            continue
        if not in_findings:
            continue
        if summary := _INLINE_SUMMARY.match(line):
            for priority, count in _INLINE_PAIR.findall(summary.group(1)):
                found.extend([_severity(priority)] * int(count))
        elif bullet := _BULLET_FINDING.match(line):
            found.append(_severity(bullet.group(1)))
    return tuple(found)


def _login(node: JSON) -> str:
    author = cast("JSON | None", node.get("author"))
    return cast("str", author["login"]).casefold() if author else ""


def _parse_pull(node: JSON) -> outcome.Pull:
    commit_nodes = cast("JSON", node["commits"])["nodes"]
    runs: set[str] = set()
    for item in cast("list[JSON]", commit_nodes):
        commit = cast("JSON", item["commit"])
        if cast("int", cast("JSON", commit["parents"])["totalCount"]) > 1:
            continue
        runs.update(_RUN_TRAILER.findall(cast("str", commit["messageBody"])))
    pr_author = _login(node)
    review_nodes = cast("list[JSON]", cast("JSON", node["reviews"])["nodes"])
    reviews: list[outcome.Review] = []
    for item in review_nodes:
        state = cast("str", item["state"])
        body = cast("str", item["body"])
        if (
            state == "PENDING"
            or not body.strip()
            or (pr_author and _login(item) == pr_author)
        ):
            continue
        reviews.append(outcome.Review(_review_severities(body)))
    return outcome.Pull(
        str(node["state"]).lower(),
        max(len(runs) - 1, 0),
        tuple(reviews),
    )


def _query_batch(
    transport: Transport, owner: str, repo: str, batch: tuple[str, ...]
) -> dict[str, outcome.Pull]:
    params = ", ".join(f"$b{i}: String!" for i in range(len(batch)))
    fields = " ".join(
        f"b{i}: pullRequests(headRefName: $b{i}, last: 1)"
        f" {{ nodes {{ {_PR_FIELDS} }} }}"
        for i in range(len(batch))
    )
    query = (
        f"query($owner: String!, $repo: String!, {params}) "
        f"{{ repository(owner: $owner, name: $repo) {{ {fields} }} }}"
    )
    variables: JSON = {
        "owner": owner,
        "repo": repo,
        **{f"b{i}": branch for i, branch in enumerate(batch)},
    }
    data = graphql(transport, query, **variables)
    repository = cast("JSON", data["repository"])
    found: dict[str, outcome.Pull] = {}
    for i, branch in enumerate(batch):
        nodes = cast("list[JSON]", cast("JSON", repository[f"b{i}"])["nodes"])
        if nodes:
            found[branch] = _parse_pull(nodes[0])
    return found


def fetch_pulls(
    transport: Transport, builds: Iterable[arm.Build]
) -> dict[tuple[str, str], outcome.Pull]:
    """Query GitHub GraphQL for pull requests matching the branches in BUILDS."""
    by_repo: dict[str, set[str]] = {}
    for build in builds:
        by_repo.setdefault(build.repo, set()).add(build.branch)
    pulls: dict[tuple[str, str], outcome.Pull] = {}
    for repo, branches in sorted(by_repo.items()):
        owner, name = repo.split("/", 1)
        for batch in batched(sorted(branches), _BATCH_SIZE, strict=False):
            for branch, pull in _query_batch(transport, owner, name, batch).items():
                pulls[(repo, branch)] = pull
    return pulls


def _lock_path(path: Path) -> Path:
    return path.with_name(f".{path.name}.lock")


def _read_jsonl(path: Path, max_version: int) -> list[JSON]:
    if not path.exists():
        return []
    raw_lines = path.read_text(encoding="utf-8").splitlines()
    entries: list[JSON] = []
    last = len(raw_lines) - 1
    for index, line in enumerate(raw_lines):
        try:
            parsed = json.loads(line)
        except ValueError:
            if index == last:
                sys.stderr.write(f"warning: skipping malformed final line in {path}\n")
                break
            raise
        if not isinstance(parsed, dict):
            msg = f"{path}: expected JSON object on line {index + 1}"
            raise TypeError(msg)
        entry = cast("JSON", parsed)
        version = entry.get("version", 1)
        if (
            not isinstance(version, int)
            or isinstance(version, bool)
            or version < 1
            or version > max_version
        ):
            msg = (
                f"{path}: unsupported version {version!r}; "
                f"supported up to {max_version}"
            )
            raise ValueError(msg)
        entries.append(entry)
    return entries


def read_builds(path: Path) -> list[arm.Build]:
    """The builds recorded in PATH, none when it does not exist."""
    return [
        arm.Build(
            issue_key=cast("str", entry["issue_key"]),
            run=cast("str", entry["run"]),
            branch=cast("str", entry["branch"]),
            repo=cast("str", entry["repo"]),
            assigned_arm=cast("str", entry["assigned_arm"]),
            ran_arm=cast("str", entry["ran_arm"]),
        )
        for entry in _read_jsonl(path, arm.VERSION)
    ]


def read_ledger(path: Path) -> list[outcome.Outcome]:
    """The rows of the ledger at PATH, none when it does not exist."""
    return [
        outcome.Outcome(
            run=cast("str", entry["run"]),
            issue_key=cast("str", entry["issue_key"]),
            assigned_arm=cast("str", entry["assigned_arm"]),
            ran_arm=cast("str", entry["ran_arm"]),
            pr_state=cast("str", entry["pr_state"]),
            fix_rounds=cast("int", entry["fix_rounds"]),
            review_rounds=cast("int", entry["review_rounds"]),
            block_findings=cast("int", entry["block_findings"]),
        )
        for entry in _read_jsonl(path, outcome.VERSION)
    ]


def read_pulls(path: Path) -> dict[tuple[str, str], outcome.Pull]:
    """The pull requests in PATH, a JSON list keyed here by repository and branch.

    Each entry has ``repo``, ``branch``, ``state``, ``fix_rounds`` and ``reviews``,
    the last a list of the severities each review round raised.
    """
    return {
        (entry["repo"], entry["branch"]): outcome.Pull(
            entry["state"],
            entry["fix_rounds"],
            tuple(outcome.Review(tuple(review)) for review in entry["reviews"]),
        )
        for entry in json.loads(path.read_text())
    }


def _repair_torn_final_line(path: Path) -> None:
    if not path.exists():
        return
    raw = path.read_text(encoding="utf-8")
    if not raw:
        return
    ends_with_newline = raw.endswith("\n")
    lines = raw.splitlines()
    last_is_valid = False
    try:
        parsed = json.loads(lines[-1])
        last_is_valid = isinstance(parsed, dict)
    except ValueError:
        last_is_valid = False
    if ends_with_newline and last_is_valid:
        return
    kept = lines if last_is_valid else lines[:-1]
    if not last_is_valid:
        sys.stderr.write(f"warning: dropping malformed final line in {path}\n")
    files.write_atomic(path, "".join(f"{line}\n" for line in kept))


def start(args: argparse.Namespace) -> int:
    """Append the new build to the builds file and print the arm it runs on."""
    record = arm.started(args.issue_key, args.run, args.branch, args.repo)
    if args.ran is not None:
        record = replace(record, ran_arm=args.ran)
    args.builds.parent.mkdir(parents=True, exist_ok=True)
    with locks.locked_path(_lock_path(args.builds), os.O_CREAT | os.O_RDWR, 0o600):
        _repair_torn_final_line(args.builds)
        files.append_text(args.builds, record.to_json() + "\n")
    sys.stdout.write(f"{record.ran_arm}\n")
    return 0


def join(args: argparse.Namespace) -> int:
    """Rewrite the ledger with one row for each recorded build."""
    builds = read_builds(args.builds)
    pulls = (
        read_pulls(args.pulls) if args.pulls is not None else fetch_pulls(gh, builds)
    )
    args.ledger.parent.mkdir(parents=True, exist_ok=True)
    with locks.locked_path(_lock_path(args.ledger), os.O_CREAT | os.O_RDWR, 0o600):
        rows = outcome.join(builds, pulls, read_ledger(args.ledger))
        files.write_atomic(args.ledger, outcome.lines(rows))
    return 0


def main(argv: list[str], prog: str) -> int:
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    choose = commands.add_parser("assign", help="print the assigned arm before launch")
    choose.add_argument("issue_key", metavar="ISSUE_KEY")
    begin = commands.add_parser("start", help="record a build and print its arm")
    begin.add_argument("issue_key", metavar="ISSUE_KEY")
    begin.add_argument("run", metavar="RUN")
    begin.add_argument("--branch", required=True)
    begin.add_argument("--repo", required=True, metavar="OWNER/REPO")
    begin.add_argument("--builds", type=Path, required=True, metavar="FILE")
    begin.add_argument(
        "--ran", choices=arm.ARMS, help="the arm that ran, when not the one assigned"
    )
    nightly = commands.add_parser("join", help="update the outcome ledger")
    nightly.add_argument("--builds", type=Path, required=True, metavar="FILE")
    nightly.add_argument(
        "--pulls",
        type=Path,
        metavar="FILE",
        help="pull request JSON snapshot; omit to query GitHub",
    )
    nightly.add_argument("--ledger", type=Path, required=True, metavar="FILE")
    args = parser.parse_args(argv)
    if args.command == "assign":
        sys.stdout.write(f"{arm.assign(args.issue_key)}\n")
        return 0
    return start(args) if args.command == "start" else join(args)
