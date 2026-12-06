"""Persist private receipts and progress for issue writes."""

import fcntl
import hashlib
import json
import os
import secrets
import tempfile
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Mapping, Sequence

    from tbhbdev.content.issues import Client, IssueRef
    from tbhbdev.content_model import Json


class JournalConflict(Refused):
    """A conflicting edit, reused key mismatch, or pending operation."""


@dataclass(frozen=True)
class IssueReceipt:
    """Durable receipt for a journaled issue write."""

    request_id: str
    issue_id: str | None
    origin: str | None
    request_digest: str
    opaque_marker: str
    revisions: dict[str, int]
    completed_steps: tuple[str, ...] = ()
    pending_steps: tuple[str, ...] = ()
    status: str = "pending"
    data: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _ActiveRequest:
    journal: IssueJournal
    request_id: str
    expected_revision: int | None = None
    origin: str | None = None


current_request: ContextVar[_ActiveRequest | None] = ContextVar(
    "current_request", default=None
)


class IssueJournal:
    """Durable private journal beside the issue cache."""

    def __init__(
        self, cache_dir: Path | None = None, *, root: Path | None = None
    ) -> None:
        if root is not None:
            self.root = root
        elif cache_dir is not None:
            self.root = cache_dir.parent / "issue-journal"
        else:
            base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
            env_root = os.environ.get("TBHBDEV_ISSUE_JOURNAL")
            self.root = Path(env_root or Path(base) / "tbhb/issue-journal")
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)

    @staticmethod
    def _key(prefix: str, value: str) -> str:
        return f"{prefix}-{hashlib.sha256(value.encode('utf-8')).hexdigest()}"

    def _save(self, name: str, payload: Json) -> None:
        with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as stream:
            stream.write((json.dumps(payload, sort_keys=True) + "\n").encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        Path(stream.name).replace(self.root / f"{name}.json")

    def _load(self, name: str) -> Json | None:
        path = self.root / f"{name}.json"
        if path.is_file():
            return cast("Json", json.loads(path.read_text(encoding="utf-8")))
        return None

    @contextmanager
    def lock_ids(self, ids: Sequence[str]) -> Generator[None]:
        """Lock affected IDs in deterministic sorted order."""
        with ExitStack() as stack:
            for name in sorted({self._key("lock", item) for item in ids}):
                fd = os.open(self.root / f"{name}.lock", os.O_CREAT | os.O_RDWR, 0o600)
                stack.callback(os.close, fd)
                fcntl.flock(fd, fcntl.LOCK_EX)
            yield

    def receipt(self, request_id: str) -> IssueReceipt | None:
        """Load a persisted receipt by request ID."""
        raw = self._load(self._key("req", request_id))
        if raw is None:
            return None
        return IssueReceipt(
            cast("str", raw["request_id"]),
            cast("str | None", raw.get("issue_id")),
            cast("str | None", raw.get("origin")),
            cast("str", raw["request_digest"]),
            cast("str", raw["opaque_marker"]),
            cast("dict[str, int]", raw["revisions"]),
            tuple(cast("list[str]", raw["completed_steps"])),
            tuple(cast("list[str]", raw["pending_steps"])),
            cast("str", raw["status"]),
            cast("dict[str, str]", raw.get("data", {})),
        )

    def origin_of(self, issue: IssueRef | str) -> str | None:
        """Return the recorded origin for an issue ID, or None."""
        issue_id = issue if isinstance(issue, str) else issue.issue_id
        state = self._load(self._key("issue", issue_id)) or {}
        return cast("str | None", state.get("origin"))

    @contextmanager
    def request(
        self,
        request_id: str,
        *,
        expected_revision: int | None = None,
        origin: str | None = None,
    ) -> Generator[None]:
        """Bind a request ID and expected revision for writes in this scope."""
        token = current_request.set(
            _ActiveRequest(self, request_id, expected_revision, origin)
        )
        try:
            yield
        finally:
            current_request.reset(token)

    def _save_receipt(self, rec: IssueReceipt) -> None:
        self._save(self._key("req", rec.request_id), cast("Json", asdict(rec)))

    def reserve(
        self, digest: str, steps: Sequence[str], issue_id: str | None = None
    ) -> IssueReceipt:
        """Reserve a request before sending it, or return a matching receipt."""
        spec = current_request.get()
        if spec is None:
            message = "no active journal request"
            raise JournalConflict(message)
        existing = self.receipt(spec.request_id)
        if existing is not None:
            if existing.request_digest != digest:
                message = f"request_id {spec.request_id!r} reused with different input"
                raise JournalConflict(message)
            return existing
        key = self._key("issue", issue_id) if issue_id is not None else None
        state = (self._load(key) if key is not None else None) or {}
        current = cast("int", state.get("revision", 0))
        if state.get("active_request_id") and state.get("pending_steps"):
            pending = ", ".join(cast("list[str]", state["pending_steps"]))
            active_id = state["active_request_id"]
            message = f"issue {issue_id} has pending steps from {active_id}: {pending}"
            raise JournalConflict(message)
        expected = spec.expected_revision
        if expected not in (None, current) and issue_id is not None:
            message = (
                f"revision conflict for {issue_id}: expected {expected}, got {current}"
            )
            raise JournalConflict(message)
        revisions = {"base": current, "current": current}
        if expected is not None:
            revisions["expected"] = expected
        rec = IssueReceipt(
            spec.request_id,
            issue_id,
            spec.origin,
            digest,
            secrets.token_hex(16),
            revisions,
            pending_steps=tuple(steps),
        )
        self._save_receipt(rec)
        if key is not None:
            state.update(active_request_id=spec.request_id, pending_steps=list(steps))
            self._save(key, state)
        return rec

    def advance(
        self,
        receipt: IssueReceipt,
        step: str,
        issue_id: str,
        *,
        data: Mapping[str, str] | None = None,
    ) -> IssueReceipt:
        """Record a completed step and advance revisions when all steps finish."""
        todo = tuple(s for s in receipt.pending_steps if s != step)
        done = not todo
        revs = dict(receipt.revisions)
        key = self._key("issue", issue_id)
        state = self._load(key) or {}
        if receipt.origin is not None:
            state["origin"] = receipt.origin
        if done:
            revs["current"] = state["revision"] = (
                cast("int", state.get("revision", 0)) + 1
            )
            state.pop("active_request_id", None)
            state.pop("pending_steps", None)
        else:
            state.update(active_request_id=receipt.request_id, pending_steps=list(todo))
        self._save(key, state)
        upd = replace(
            receipt,
            issue_id=issue_id,
            revisions=revs,
            completed_steps=(*receipt.completed_steps, step),
            pending_steps=todo,
            status="completed" if done else "pending",
            data={**receipt.data, **(data or {})},
        )
        self._save_receipt(upd)
        return upd


def _parse_issue_id(ref_cls: type[IssueRef], issue_id: str) -> IssueRef:
    repo_part, number_part = issue_id.rsplit("#", 1)
    owner, repo = repo_part.split("/", 1)
    return ref_cls(owner, repo, int(number_part))


def write_project(
    ref: IssueRef,
    project: str,
    fields: Mapping[str, Json] | None,
    ops: tuple[Client, str, Callable[..., None], str, str],
    state: tuple[IssueJournal, IssueReceipt] | None = None,
) -> None:
    """Add an issue to a project and set fields, skipping completed steps."""
    api, caller, audit, add_item_q, set_field_q = ops
    journal, receipt = state or (None, None)
    if receipt is not None and "add_to_project" in receipt.completed_steps:
        item_id = receipt.data["project_item_id"]
    else:
        content = api.rest("GET", ref.path)["node_id"]
        response = api.graphql(add_item_q, {"project": project, "content": content})
        audit(ref, "add_to_project", caller=caller)
        data = cast("Json", response["data"])
        added = cast("Json", data["addProjectV2ItemById"])
        item_id = cast("str", cast("Json", added["item"])["id"])
        if journal is not None and receipt is not None:
            data = {"project_item_id": item_id}
            receipt = journal.advance(
                receipt, "add_to_project", ref.issue_id, data=data
            )
    for field_id, value in (fields or {}).items():
        step = f"set_project_field:{field_id}"
        if receipt is not None and step in receipt.completed_steps:
            continue
        req: Json = {
            "project": project,
            "item": item_id,
            "field": field_id,
            "value": value,
        }
        api.graphql(set_field_q, req)
        audit(ref, "set_project_field", caller=caller)
        if journal is not None and receipt is not None:
            receipt = journal.advance(receipt, step, ref.issue_id)


def create_issue(
    req: tuple[Client, str, Json, str],
    proj: tuple[str | None, Mapping[str, Json] | None],
    ops: tuple[type[IssueRef], Callable[..., None], str, str],
) -> IssueRef:
    """Execute or resume a journaled or unjournaled issue creation."""
    api, repo, payload, caller = req
    project, fields = proj
    ref_cls, audit, add_item_q, set_field_q = ops
    write_ops = (api, caller, audit, add_item_q, set_field_q)

    def _post() -> IssueRef:
        owner, name = repo.split("/")
        result = api.rest("POST", f"/repos/{repo}/issues", payload)
        ref = ref_cls(owner, name, cast("int", result["number"]))
        audit(ref, "create_issue", "pass", caller=caller)
        return ref

    active = current_request.get()
    if active is None:
        ref = _post()
        if project is not None:
            write_project(ref, project, fields, write_ops)
        return ref
    p_steps = ["add_to_project", *(f"set_project_field:{f}" for f in (fields or {}))]
    steps = ["create_issue", *(p_steps if project is not None else [])]
    inputs: Json = {
        "repo": repo,
        "payload": payload,
        "project": project,
        "fields": dict(fields or {}),
        "origin": active.origin,
    }
    raw = json.dumps({"op": "create_issue", "payload": inputs}, sort_keys=True)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    journal = active.journal
    with journal.lock_ids([f"request:{active.request_id}"]):
        receipt = journal.reserve(digest, steps)
        if receipt.issue_id is None:
            ref = _post()
            receipt = journal.advance(receipt, "create_issue", ref.issue_id)
        else:
            ref = _parse_issue_id(ref_cls, receipt.issue_id)
        if project is not None and receipt.pending_steps:
            write_project(ref, project, fields, write_ops, (journal, receipt))
        return ref
