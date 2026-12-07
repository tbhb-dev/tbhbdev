"""Load issue rows from local files and credential-scoped snapshots."""

import argparse
import json
import os
import re
import sqlite3
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, cast

from tbhbdev import userconfig
from tbhbdev.content.issue_client import GitHubClient, IssueRef
from tbhbdev.content.issue_snapshot import IssueSnapshotStore, SnapshotScope
from tbhbdev.content_model import Refused
from tbhbdev.support import gh_command
from tbhbdev.support.git import git
from tbhbdev.support.github import valid_repo

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tbhbdev.content_model import Json


_ORIGIN = re.compile(
    r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([^/]+/[^/]+)/?",
    re.IGNORECASE,
)


def _page_number(raw: str, minimum: int) -> int:
    value = int(raw)
    if value < minimum:
        msg = f"expected >= {minimum}, got {raw!r}"
        raise argparse.ArgumentTypeError(msg)
    return value


def add_read_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true")
    freshness = parser.add_mutually_exclusive_group()
    freshness.add_argument(
        "--offline", action="store_true", help="Read a saved snapshot."
    )
    freshness.add_argument(
        "--snapshot", action="store_true", help="Read a saved snapshot."
    )
    freshness.add_argument(
        "--fresh", action="store_true", help="Refresh the snapshot from GitHub."
    )


def add_page_flags(parser: argparse.ArgumentParser, *, snapshot: bool = False) -> None:
    def cursor(raw: str) -> int | str:
        return raw if snapshot and raw.startswith("snap:") else _page_number(raw, 0)

    parser.add_argument("--limit", type=lambda raw: _page_number(raw, 1))
    parser.add_argument("--cursor", type=cursor, default=0)


def has_local_store() -> bool:
    return userconfig.load_issue().store is not None


def local_store(default: str = ".tbhbdev/issues.json") -> Path:
    return userconfig.load_issue().store or Path(default)


def load_store(path: Path) -> Json:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("issues"), list):
        msg = "invalid issue store format"
        raise TypeError(msg)
    return cast("Json", data)


def find_issue(issues: list[Json], issue_id: str) -> tuple[int, Json]:
    for index, item in enumerate(issues):
        if item.get("id") == issue_id:
            return index, item
    msg = f"issue {issue_id} not found"
    raise Refused(msg)


def read_local(args: argparse.Namespace) -> str:
    if args.fresh:
        msg = "live issue source is unavailable"
        raise RuntimeError(msg)
    store = load_store(local_store())
    if args.offline and store.get("allow_offline") is False:
        msg = "offline reads are disabled for this store"
        raise Refused(msg)
    issues = cast("list[Json]", store["issues"])
    if args.verb == "list":
        page, _cursor = slice_page(issues, args.cursor, args.limit)
        if args.json:
            return json.dumps({"issues": page})
        rows = (
            f"{row.get('id')}\t{row.get('state')}\t{row.get('title')}" for row in page
        )
        return "\n".join(rows) or "(no issues)"
    _, item = find_issue(issues, args.id)
    if args.json:
        return json.dumps(item)
    return (
        f"{item.get('id')}: {item.get('title')}"
        f" [{item.get('state')}] (v{item.get('version')})"
    )


def slice_page(
    rows: list[Json], offset: int, limit: int | None
) -> tuple[list[Json], int | None]:
    end = offset + limit if limit is not None else len(rows)
    return rows[offset:end], end if end < len(rows) else None


def _snapshot_store(repos: list[str], ref: IssueRef | str | None) -> IssueSnapshotStore:
    if isinstance(ref, IssueRef):
        repos = [f"{ref.owner}/{ref.repo}"]
    if not repos:
        repo = os.environ.get("GH_REPO", "").removeprefix("github.com/")
        if not repo:
            code, url = git("remote", "get-url", "origin")
            if code == 0 and (match := _ORIGIN.fullmatch(url)):
                repo = match[1].removesuffix(".git")
        if not repo:
            msg = "cannot resolve the current GitHub repository; supply --repo"
            raise RuntimeError(msg)
        repos = [repo]
    if not all(valid_repo(repo) for repo in repos):
        msg = "expected owner/repo"
        raise argparse.ArgumentTypeError(msg)
    token = gh_command.run([gh_command.GH, "auth", "token"], stdin="").stdout.strip()
    if not token:
        msg = "no GitHub credential for issue snapshots"
        raise Refused(msg)
    scope = SnapshotScope(sha256(token.encode()).hexdigest(), tuple(repos))
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    directory = cache / "tbhb" / "issue-snapshots"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return IssueSnapshotStore(directory / f"{scope.key}.sqlite3", scope)


def read_snapshot(
    args: argparse.Namespace,
    filters: Mapping[str, str],
    ref: IssueRef | str | None,
) -> tuple[list[Json], int | str | None]:
    cursor, limit = args.cursor, args.limit
    token = cursor if isinstance(cursor, str) else None
    if token is not None and limit is None:
        msg = "a snapshot cursor requires the original --limit"
        raise argparse.ArgumentTypeError(msg)
    refresh = args.fresh and token is None
    api = GitHubClient() if refresh else None
    try:
        store = _snapshot_store(args.repo or [], ref)
        raw = store.run_snapshot(api, offline=not refresh).rows["issue"]
        if limit is None or (cursor and token is None):
            return raw, None
        reader = json.dumps([store.scope.key, filters], sort_keys=True)
        return store.page("issue", reader, limit=limit, cursor=token)
    except sqlite3.Error as exc:
        msg = f"cannot read issue snapshot: {exc}"
        raise RuntimeError(msg) from None
