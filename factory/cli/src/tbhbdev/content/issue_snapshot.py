"""SQLite store for complete issue snapshots scoped to a credential and access set."""

import json
import sqlite3
from contextlib import closing, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NoReturn, cast

from tbhbdev.content.issue_snapshot_source import page_repo, page_work_items
from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from tbhbdev.content.issue_client import Client
    from tbhbdev.content_model import Json

_SCHEMA = """CREATE TABLE IF NOT EXISTS snapshot_meta (
id INTEGER PRIMARY KEY CHECK (id = 1), scope_key TEXT NOT NULL,
credential TEXT NOT NULL, access_set_json TEXT NOT NULL, published_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS snapshot_rows (kind TEXT NOT NULL, row_key TEXT NOT NULL,
row_json TEXT NOT NULL, PRIMARY KEY (kind, row_key));
CREATE TABLE IF NOT EXISTS snapshot_cursor (id INTEGER PRIMARY KEY CHECK (id = 1),
seq INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS snapshot_delivery (delivery_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS snapshot_comparison (id INTEGER PRIMARY KEY CHECK (id = 1),
compared_at TEXT NOT NULL, work_project TEXT);
CREATE TABLE IF NOT EXISTS snapshot_revoked (credential TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS snapshot_pins (snapshot_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS snapshot_pin_rows (snapshot_id TEXT NOT NULL,
kind TEXT NOT NULL, row_key TEXT NOT NULL, row_json TEXT NOT NULL,
PRIMARY KEY (snapshot_id, kind, row_key));"""
_PREFIX = "snap"


def _refuse(message: str) -> NoReturn:
    raise Refused(message)


def _digest(*parts: object) -> str:
    return sha256(json.dumps(parts).encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class SnapshotScope:
    """Credential and normalized repository access set for a snapshot store."""

    credential: str
    access_set: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.credential.strip():
            _refuse("snapshot credential must not be blank")
        norm = tuple(
            sorted({r.strip().casefold() for r in self.access_set if r.strip()})
        )
        if any("/" not in r for r in norm):
            _refuse("invalid repository in access set")
        object.__setattr__(self, "access_set", norm)

    @property
    def key(self) -> str:
        b = json.dumps([self.credential, list(self.access_set)]).encode("utf-8")
        return sha256(b).hexdigest()


@dataclass(frozen=True)
class SnapshotResult:
    """Published rows by kind and the seconds since they were published."""

    rows: dict[str, list[Json]]
    age_seconds: float


@dataclass(frozen=True)
class DeliveryEvent:
    """Buffered change delivery captured during snapshot bootstrap."""

    kind: Literal["repository", "issue", "work_item"]
    action: Literal["upsert", "delete"] = "upsert"
    key: str = ""
    payload: Json = field(default_factory=dict)


@dataclass(frozen=True)
class EventBatch:
    """Gateway window and the delivery IDs covered by its refresh."""

    after: int
    cursor: int
    delivery_ids: set[str]

    def advance(self, conn: sqlite3.Connection) -> None:
        """Commit the receipts and cursor inside the caller's row transaction."""
        current = conn.execute("SELECT seq FROM snapshot_cursor").fetchone()
        if (current[0] if current else 0) != self.after:
            _refuse("snapshot changed during refresh; retry pickup")
        conn.executemany(
            "INSERT OR IGNORE INTO snapshot_delivery VALUES (?)",
            [(key,) for key in self.delivery_ids],
        )
        conn.execute(
            "INSERT OR REPLACE INTO snapshot_cursor VALUES (1, ?)", (self.cursor,)
        )


class IssueSnapshotStore:
    """Credential- and access-set-scoped SQLite store for issue snapshots."""

    def __init__(self, db_path: Path | str, scope: SnapshotScope) -> None:
        self.db_path, self.scope = Path(db_path), scope
        self._capture_buffer: list[DeliveryEvent] | None = None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.executescript(_SCHEMA)
            row = conn.execute(
                "SELECT scope_key FROM snapshot_meta WHERE id = 1"
            ).fetchone()
            if row is not None and row[0] != self.scope.key:
                _refuse("snapshot store scope mismatch")

    def _refuse_if_revoked(self, conn: sqlite3.Connection) -> None:
        query = "SELECT 1 FROM snapshot_revoked WHERE credential = ?"
        if conn.execute(query, (self.scope.credential,)).fetchone():
            _refuse("credential revoked")

    def revoke_credential(self) -> None:
        """Drop this credential's cached data so later reads are refused."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT OR IGNORE INTO snapshot_revoked VALUES (?)",
                (self.scope.credential,),
            )
            conn.execute("DELETE FROM snapshot_meta")
            conn.execute("DELETE FROM snapshot_rows")
            conn.execute("DELETE FROM snapshot_cursor")
            conn.execute("DELETE FROM snapshot_delivery")
            conn.execute("DELETE FROM snapshot_comparison")
            conn.execute("DELETE FROM snapshot_pins")
            conn.execute("DELETE FROM snapshot_pin_rows")

    def deliver(self, event: DeliveryEvent) -> None:
        """Buffer a delivery event while bootstrap capture is active."""
        if self._capture_buffer is None:
            _refuse("cannot buffer delivery outside bootstrap capture")
        self._capture_buffer.append(event)

    def _publish(
        self,
        targets: dict[str, dict[str, Json]],
        comparison: tuple[str, str | None],
        events: EventBatch,
    ) -> None:
        s, now = self.scope, datetime.now(UTC).isoformat()
        meta = (s.key, s.credential, json.dumps(list(s.access_set)), now)
        rows = [
            (k, key, json.dumps(r))
            for k, rs in targets.items()
            for key, r in sorted(rs.items())
        ]
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._refuse_if_revoked(conn)
            if conn.execute(
                "SELECT 1 FROM snapshot_comparison WHERE compared_at > ?",
                (comparison[0],),
            ).fetchone():
                _refuse("newer comparison already published; retry pickup")
            events.advance(conn)
            conn.execute(
                "INSERT OR REPLACE INTO snapshot_comparison VALUES (1, ?, ?)",
                comparison,
            )
            conn.execute(
                "INSERT OR REPLACE INTO snapshot_meta VALUES (1, ?, ?, ?, ?)", meta
            )
            conn.execute("DELETE FROM snapshot_rows")
            conn.executemany("INSERT INTO snapshot_rows VALUES (?, ?, ?)", rows)

    def event_state(self) -> tuple[int, datetime | None, str | None]:
        """Return the applied sequence, last full read and its Work project."""
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("BEGIN")
            self._refuse_if_revoked(conn)
            cursor = self.event_cursor(conn)
            compared, project = conn.execute(
                "SELECT compared_at, work_project FROM snapshot_comparison"
            ).fetchone() or (None, None)
        last_read = datetime.fromisoformat(compared) if compared is not None else None
        return cursor, last_read, project

    def event_cursor(self, conn: sqlite3.Connection | None = None) -> int:
        """Return the last gateway sequence applied to the published rows."""
        db = nullcontext(conn) if conn else closing(sqlite3.connect(self.db_path))
        with db as reader:
            row = reader.execute("SELECT seq FROM snapshot_cursor").fetchone()
        return row[0] if row else 0

    def pending_deliveries(self, delivery_ids: set[str]) -> set[str]:
        """Find delivery IDs that still need to be applied."""
        query = "SELECT 1 FROM snapshot_delivery WHERE delivery_id = ?"
        with closing(sqlite3.connect(self.db_path)) as conn:
            return {d for d in delivery_ids if not conn.execute(query, (d,)).fetchone()}

    def apply_refresh(
        self, rows: dict[tuple[str, str], Json | None], events: EventBatch
    ) -> None:
        """Commit changed rows, removed rows, and the gateway cursor together."""
        now = datetime.now(UTC).isoformat()
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._refuse_if_revoked(conn)
            if conn.execute("SELECT 1 FROM snapshot_meta").fetchone() is None:
                _refuse("no snapshot published")
            events.advance(conn)
            for key, row in rows.items():
                if row is None:
                    conn.execute(
                        "DELETE FROM snapshot_rows WHERE kind = ? AND row_key = ?", key
                    )
                else:
                    conn.execute(
                        "INSERT OR REPLACE INTO snapshot_rows VALUES (?, ?, ?)",
                        (*key, json.dumps(row)),
                    )
            conn.execute("UPDATE snapshot_meta SET published_at = ?", (now,))

    def bootstrap(
        self,
        api: Client,
        *,
        work_project: str | None = None,
        events: EventBatch | None = None,
    ) -> None:
        """Page repository states and Work items under capture, replay, and publish.

        The gateway batch checkpoints the sequence read before the first fetch.
        Publish it with the rows so later events can replay from that sequence.
        """
        cursor, _, saved_project = self.event_state()
        work_project = work_project or saved_project
        started = datetime.now(UTC).isoformat()
        self._capture_buffer = []
        t: dict[str, dict[str, Json]] = {"repository": {}, "issue": {}, "work_item": {}}
        try:
            for repo in self.scope.access_set:
                t["repository"][repo], repo_issues = page_repo(api, repo)
                t["issue"].update(repo_issues)
            if work_project:
                t["work_item"] = page_work_items(api, work_project)
            buffered = list(self._capture_buffer)
        finally:
            self._capture_buffer = None

        for ev in buffered:
            bucket = t[ev.kind]
            if ev.action == "delete":
                bucket.pop(ev.key, None)
            else:
                bucket[ev.key] = bucket.get(ev.key, {}) | ev.payload
        self._publish(
            t, (started, work_project), events or EventBatch(cursor, cursor, set())
        )

    def list_rows(
        self, kind: Literal["repository", "issue", "work_item"]
    ) -> list[Json]:
        """Return published rows for the given snapshot kind."""
        with closing(sqlite3.connect(self.db_path)) as conn:
            self._refuse_if_revoked(conn)
            rows = conn.execute(
                "SELECT row_json FROM snapshot_rows WHERE kind = ? ORDER BY row_key",
                (kind,),
            ).fetchall()
            return [cast("Json", json.loads(r[0])) for r in rows]

    def _pin(self, conn: sqlite3.Connection) -> str:
        meta = conn.execute("SELECT published_at FROM snapshot_meta").fetchone()
        if meta is None:
            _refuse("no snapshot published")
        sid = _digest(meta[0])
        conn.execute("INSERT OR IGNORE INTO snapshot_pins VALUES (?)", (sid,))
        conn.execute(
            "INSERT OR IGNORE INTO snapshot_pin_rows SELECT ?, kind, row_key, row_json "
            "FROM snapshot_rows",
            (sid,),
        )
        return sid

    def page(
        self,
        kind: Literal["repository", "issue", "work_item"],
        reader: str,
        *,
        limit: int,
        cursor: str | None = None,
    ) -> tuple[list[Json], str | None]:
        """Return one page of rows pinned to a snapshot and the next cursor.

        A cursor is a ``snap:`` token binding the snapshot, query, and reader.
        """
        if limit < 1:
            _refuse("page limit must be positive")
        who, query = _digest(reader), _digest(kind, limit)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._refuse_if_revoked(conn)
            if cursor is None:
                sid, offset = self._pin(conn), 0
            else:
                tag, sid, c_query, c_who, c_offset = (cursor.split(":") + [""] * 5)[:5]
                if tag != _PREFIX or not c_offset.isdigit():
                    _refuse("invalid snapshot cursor")
                if c_who != who:
                    _refuse("snapshot cursor belongs to another reader")
                if c_query != query:
                    _refuse("snapshot cursor belongs to another query")
                offset = int(c_offset)
                known = conn.execute(
                    "SELECT 1 FROM snapshot_pins WHERE snapshot_id = ?", (sid,)
                ).fetchone()
                if known is None:
                    _refuse("unknown snapshot")
            rows = conn.execute(
                "SELECT row_json FROM snapshot_pin_rows WHERE snapshot_id = ? "
                "AND kind = ? ORDER BY row_key LIMIT ? OFFSET ?",
                (sid, kind, limit + 1, offset),
            ).fetchall()
        more = len(rows) > limit
        nxt = f"{_PREFIX}:{sid}:{query}:{who}:{offset + limit}" if more else None
        return [cast("Json", json.loads(r[0])) for r in rows[:limit]], nxt

    def run_snapshot(
        self,
        api: Client | None = None,
        *,
        offline: bool = False,
        work_project: str | None = None,
    ) -> SnapshotResult:
        """Return published rows and their age, refreshing first unless offline.

        Offline serves the last complete snapshot; fresh needs an authorized client.
        """
        if not offline:
            if api is None:
                _refuse("fresh snapshot requires an authorized client")
            self.bootstrap(api, work_project=work_project)
        kinds: dict[str, list[Json]] = {"repository": [], "issue": [], "work_item": []}
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("BEGIN")
            self._refuse_if_revoked(conn)
            query = "SELECT published_at FROM snapshot_meta WHERE scope_key = ?"
            meta = conn.execute(query, (self.scope.key,)).fetchone()
            if meta is None:
                _refuse("no snapshot published")
            query = "SELECT kind, row_json FROM snapshot_rows ORDER BY row_key"
            for kind, row in conn.execute(query):
                kinds[kind].append(cast("Json", json.loads(row)))
        age = (datetime.now(UTC) - datetime.fromisoformat(meta[0])).total_seconds()
        return SnapshotResult(kinds, age)
