"""SQLite-backed issue snapshot store for consistent paged and offline reads."""

import hashlib
import json
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast
from uuid import uuid4

from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Mapping, Sequence

    from tbhbdev.content.issue_client import IssueRef
    from tbhbdev.content_model import Json

_SCHEMA = """
CREATE TABLE IF NOT EXISTS credentials (
    principal TEXT PRIMARY KEY,
    access_set TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id TEXT PRIMARY KEY,
    principal TEXT NOT NULL,
    access_set TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at REAL NOT NULL,
    published_at REAL
);
CREATE TABLE IF NOT EXISTS snapshot_issues (
    snapshot_id TEXT NOT NULL,
    sort_key TEXT NOT NULL,
    address TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, address)
);
CREATE TABLE IF NOT EXISTS buffered_changes (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id TEXT NOT NULL,
    address TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cursors (
    token TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL,
    principal TEXT NOT NULL,
    query_hash TEXT NOT NULL,
    offset INTEGER NOT NULL,
    created_at REAL NOT NULL
);
"""


def _snapshot_db_path() -> Path:
    return Path(
        os.environ.get(
            "TBHBDEV_ISSUE_SNAPSHOT_DB",
            str(Path.home() / ".local/state/tbhb/issue-snapshots.db"),
        )
    )


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(_SCHEMA)
    return conn


def _current_principal() -> str:
    if explicit := os.environ.get("TBHBDEV_ISSUE_PRINCIPAL"):
        return explicit
    if token := (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
        return f"token:{hashlib.sha256(token.encode('utf-8')).hexdigest()[:16]}"
    return "default"


def _invalidate_principal(conn: sqlite3.Connection, principal: str) -> None:
    conn.execute(
        "DELETE FROM snapshot_issues WHERE snapshot_id IN "
        "(SELECT snapshot_id FROM snapshots WHERE principal = ?)",
        (principal,),
    )
    conn.execute(
        "DELETE FROM buffered_changes WHERE snapshot_id IN "
        "(SELECT snapshot_id FROM snapshots WHERE principal = ?)",
        (principal,),
    )
    conn.execute("DELETE FROM cursors WHERE principal = ?", (principal,))
    conn.execute("DELETE FROM snapshots WHERE principal = ?", (principal,))


def revoke_credential(db_path: Path, principal: str) -> None:
    """Revoke a principal's credential and invalidate its cached snapshot data."""
    with _connect(db_path) as conn:
        _invalidate_principal(conn, principal)
        conn.execute(
            "INSERT INTO credentials(principal, access_set, revoked, updated_at) "
            "VALUES(?, '[]', 1, ?) ON CONFLICT(principal) DO UPDATE SET "
            "revoked = 1, updated_at = excluded.updated_at",
            (principal, time.time()),
        )


def record_buffered_change(
    db_path: Path, address: str, event_type: str, payload: Mapping[str, object]
) -> None:
    """Record a delivery change for any active staging snapshot."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT snapshot_id FROM snapshots WHERE status = 'staging'"
        ).fetchall()
        encoded = json.dumps(dict(payload))
        for (snapshot_id,) in rows:
            conn.execute(
                "INSERT INTO buffered_changes("
                "snapshot_id, address, event_type, payload) VALUES(?, ?, ?, ?)",
                (snapshot_id, address, event_type, encoded),
            )


def _require_active_credential(conn: sqlite3.Connection, principal: str) -> None:
    revoked = os.environ.get("TBHBDEV_ISSUE_CREDENTIAL_REVOKED") == "1"
    if not revoked:
        row = conn.execute(
            "SELECT revoked FROM credentials WHERE principal = ?", (principal,)
        ).fetchone()
        revoked = bool(row and row[0])
    if revoked:
        _invalidate_principal(conn, principal)
        conn.commit()
        msg = f"credential for {principal} is revoked"
        raise Refused(msg)


def _replay_buffered_changes(conn: sqlite3.Connection, snapshot_id: str) -> None:
    changes = conn.execute(
        "SELECT address, event_type, payload FROM buffered_changes "
        "WHERE snapshot_id = ? ORDER BY change_id ASC",
        (snapshot_id,),
    ).fetchall()
    for address, event_type, raw_payload in changes:
        patch = cast("Json", json.loads(raw_payload))
        existing = conn.execute(
            "SELECT payload FROM snapshot_issues WHERE snapshot_id = ? AND address = ?",
            (snapshot_id, address),
        ).fetchone()
        if existing is None:
            continue
        row = cast("Json", json.loads(existing[0]))
        if event_type == "delete":
            conn.execute(
                "DELETE FROM snapshot_issues WHERE snapshot_id = ? AND address = ?",
                (snapshot_id, address),
            )
            continue
        if event_type == "fields" and isinstance(patch, dict):
            fields = cast("Json", row.get("fields", {}))
            fields.update(patch)
            row["fields"] = fields
        else:
            row.update(patch)
        conn.execute(
            "UPDATE snapshot_issues SET payload = ? "
            "WHERE snapshot_id = ? AND address = ?",
            (json.dumps(row), snapshot_id, address),
        )


def _bootstrap_snapshot(
    conn: sqlite3.Connection,
    principal: str,
    repos: Sequence[str],
    fetch_all: Callable[[Sequence[str]], tuple[list[Json], list[str]]],
) -> tuple[str | None, list[str]]:
    snapshot_id = uuid4().hex
    now = time.time()
    access_set = json.dumps(sorted({r.casefold() for r in repos}))
    conn.execute(
        "INSERT INTO snapshots(snapshot_id, principal, access_set, status, created_at) "
        "VALUES(?, ?, ?, 'staging', ?)",
        (snapshot_id, principal, access_set, now),
    )
    conn.commit()
    detailed, problems = fetch_all(repos)
    if problems:
        conn.execute(
            "DELETE FROM buffered_changes WHERE snapshot_id = ?", (snapshot_id,)
        )
        conn.execute("DELETE FROM snapshots WHERE snapshot_id = ?", (snapshot_id,))
        conn.commit()
        return None, problems
    detailed.sort(
        key=lambda row: (row["id"] is None, str(row["id"]), str(row["address"]))
    )
    for idx, row in enumerate(detailed):
        conn.execute(
            "INSERT INTO snapshot_issues(snapshot_id, sort_key, address, payload) "
            "VALUES(?, ?, ?, ?)",
            (
                snapshot_id,
                f"{idx:08d}:{row['address']}",
                row["address"],
                json.dumps(row),
            ),
        )
    _replay_buffered_changes(conn, snapshot_id)
    published_at = time.time()
    conn.execute(
        "UPDATE snapshots SET status = 'published', published_at = ? "
        "WHERE snapshot_id = ?",
        (published_at, snapshot_id),
    )
    conn.execute(
        "INSERT INTO credentials(principal, access_set, revoked, updated_at) "
        "VALUES(?, ?, 0, ?) ON CONFLICT(principal) DO UPDATE SET "
        "access_set = excluded.access_set, revoked = 0, "
        "updated_at = excluded.updated_at",
        (principal, access_set, published_at),
    )
    conn.commit()
    return snapshot_id, []


def _query_hash(
    verb: str,
    repos: Sequence[str],
    ref: IssueRef | str | None,
    sections: Sequence[str],
    filters: Mapping[str, str],
) -> str:
    canonical = {
        "verb": verb,
        "repos": sorted(r.casefold() for r in repos),
        "ref": None if ref is None else getattr(ref, "issue_id", str(ref)),
        "sections": list(sections),
        "filters": sorted(filters.items()),
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()


def _latest_snapshot(
    conn: sqlite3.Connection, principal: str, repos: Sequence[str]
) -> tuple[str, float] | None:
    access_set = json.dumps(sorted({r.casefold() for r in repos}))
    row = conn.execute(
        "SELECT snapshot_id, published_at FROM snapshots "
        "WHERE principal = ? AND status = 'published' AND access_set = ? "
        "ORDER BY published_at DESC LIMIT 1",
        (principal, access_set),
    ).fetchone()
    if row is not None:
        return str(row[0]), float(row[1])
    target = {r.casefold() for r in repos}
    candidates = conn.execute(
        "SELECT snapshot_id, access_set, published_at FROM snapshots "
        "WHERE principal = ? AND status = 'published' ORDER BY published_at DESC",
        (principal,),
    ).fetchall()
    for snap_id, raw_set, pub_at in candidates:
        if target.issubset(set(json.loads(raw_set))):
            return str(snap_id), float(pub_at)
    return None


def _resolve_cursor(
    conn: sqlite3.Connection, token: str, principal: str, qhash: str
) -> tuple[str, int, float]:
    c_row = conn.execute(
        "SELECT c.snapshot_id, c.principal, c.query_hash, "
        "c.offset, s.status, s.published_at "
        "FROM cursors c JOIN snapshots s ON c.snapshot_id = s.snapshot_id "
        "WHERE c.token = ?",
        (token,),
    ).fetchone()
    if c_row is None or c_row[4] != "published":
        msg = "snapshot cursor is invalid or invalidated"
        raise Refused(msg)
    if c_row[1] != principal:
        msg = "cursor belongs to another principal"
        raise Refused(msg)
    if c_row[2] != qhash:
        msg = "cursor does not match query"
        raise Refused(msg)
    return str(c_row[0]), int(c_row[3]), float(c_row[5])


@dataclass(frozen=True)
class SnapshotHooks:
    """Callbacks from issue_read for fetching, projecting, and printing rows."""

    fetch_all: Callable[[Sequence[str]], tuple[list[Json], list[str]]]
    project_rows: Callable[
        [list[Json], IssueRef | str | None, Sequence[str], Mapping[str, str]],
        list[Json],
    ]
    view_result: Callable[[list[Json], IssueRef | str, list[str]], Json | None]
    print_rows: Callable[[list[Json], Sequence[str], list[str]], None]


def _acquire_snapshot(
    conn: sqlite3.Connection,
    args: argparse.Namespace,
    scope: tuple[str, Sequence[str], str],
    fetch_all: Callable[[Sequence[str]], tuple[list[Json], list[str]]],
) -> tuple[str | None, int, float | None, list[str]]:
    principal, repos, qhash = scope
    raw_cursor = str(getattr(args, "cursor", "0"))
    if raw_cursor.startswith("snap:"):
        snapshot_id, offset, published_at = _resolve_cursor(
            conn, raw_cursor, principal, qhash
        )
        return snapshot_id, offset, published_at, []
    offset = int(raw_cursor) if raw_cursor.isdigit() else 0
    if args.fresh:
        try:
            snapshot_id, problems = _bootstrap_snapshot(
                conn, principal, repos, fetch_all
            )
        except Refused:
            _invalidate_principal(conn, principal)
            conn.commit()
            raise
        return snapshot_id, offset, (time.time() if snapshot_id else None), problems
    found = _latest_snapshot(conn, principal, repos)
    if found is not None:
        return found[0], offset, found[1], []
    if args.offline:
        msg = "no complete offline snapshot available"
        raise RuntimeError(msg)
    snapshot_id, problems = _bootstrap_snapshot(conn, principal, repos, fetch_all)
    return snapshot_id, offset, (time.time() if snapshot_id else None), problems


def run_snapshot(
    args: argparse.Namespace,
    filters: dict[str, str],
    ref: IssueRef | str | None,
    repos: Sequence[str],
    hooks: SnapshotHooks,
) -> int:
    """Execute a snapshot-backed list or view read."""
    sections = args.include or []
    principal = _current_principal()
    qhash = _query_hash(args.verb, repos, ref, sections, filters)
    with _connect(_snapshot_db_path()) as conn:
        _require_active_credential(conn, principal)
        snapshot_id, offset, published_at, problems = _acquire_snapshot(
            conn, args, (principal, repos, qhash), hooks.fetch_all
        )
        raw_rows: list[Json] = []
        if snapshot_id is not None:
            stored = conn.execute(
                "SELECT payload FROM snapshot_issues "
                "WHERE snapshot_id = ? ORDER BY sort_key ASC",
                (snapshot_id,),
            ).fetchall()
            raw_rows = [cast("Json", json.loads(raw)) for (raw,) in stored]
        rows = (
            hooks.project_rows(raw_rows, ref, sections, filters)
            if snapshot_id is not None
            else []
        )
        age = max(0.0, time.time() - published_at) if published_at is not None else None
        result: Json = {
            "schema_version": 1,
            "complete": not problems,
            "problems": problems,
            "snapshot_id": snapshot_id,
            "age_seconds": age,
        }
        if ref is not None:
            result["issue"] = hooks.view_result(rows, ref, problems)
        else:
            limit = getattr(args, "limit", None)
            end = offset + limit if limit is not None else len(rows)
            page = rows[offset:end]
            next_cursor: str | None = None
            if snapshot_id is not None and end < len(rows):
                next_cursor = f"snap:{uuid4().hex}"
                conn.execute(
                    "INSERT INTO cursors("
                    "token, snapshot_id, principal, query_hash, offset, created_at"
                    ") VALUES(?, ?, ?, ?, ?, ?)",
                    (next_cursor, snapshot_id, principal, qhash, end, time.time()),
                )
                conn.commit()
            rows = page
            result.update(issues=rows, next_cursor=next_cursor)
    if args.json:
        print(json.dumps(result))
    else:
        hooks.print_rows(rows, sections, problems)
    return 2 if problems else 0
