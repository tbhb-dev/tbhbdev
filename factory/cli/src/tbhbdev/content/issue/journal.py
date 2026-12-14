"""Persist private receipts and progress for issue writes."""

import hashlib
import json
import os
import secrets
import tempfile
from contextlib import ExitStack, contextmanager, suppress
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from subprocess import CalledProcessError  # nosec B404
from typing import TYPE_CHECKING, cast

from tbhbdev import userconfig
from tbhbdev.content.model import Refused
from tbhbdev.support import locks

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator, Mapping, Sequence

    from tbhbdev.content.issue_client import Client, IssueRef
    from tbhbdev.support.json import Json


ADD_ITEM = """mutation($project: ID!, $content: ID!) {
  addProjectV2ItemById(input: {projectId: $project, contentId: $content}) {
    item { id }
  }
}"""
_PROJECT_ITEMS = """query($content: ID!, $cursor: String) {
  node(id: $content) {
    ... on Issue {
      projectItems(first: 100, after: $cursor, includeArchived: true) {
        nodes { id project { id } }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}"""
SET_FIELD = """mutation($project: ID!, $item: ID!, $field: ID!,
                       $value: ProjectV2FieldValue!) {
  updateProjectV2ItemFieldValue(input: {
    projectId: $project, itemId: $item, fieldId: $field, value: $value
  }) { projectV2Item { id } }
}"""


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
    data: dict[str, str | int] = field(default_factory=dict)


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
            self.root = userconfig.issue_journal_path()
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)

    @staticmethod
    def _key(prefix: str, value: str) -> str:
        return f"{prefix}-{hashlib.sha256(value.encode('utf-8')).hexdigest()}"

    def _save(self, name: str, payload: Mapping[str, object]) -> None:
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
                stack.enter_context(
                    locks.locked_path(
                        self.root / f"{name}.lock", os.O_CREAT | os.O_RDWR, 0o600
                    )
                )
            yield

    def receipt(self, request_id: str) -> IssueReceipt | None:
        """Load a persisted receipt by request ID."""
        raw = self._load(self._key("req", request_id))
        return None if raw is None else _receipt_from(raw)

    def watermark(self) -> int:
        """Return the position of the last receipt write in this journal."""
        return cast("int", (self._load("watermark") or {}).get("seq", 0))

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
        with self.lock_ids(["watermark"]):
            seq = self.watermark() + 1
            self._save("watermark", {"seq": seq})
            self._save(self._key("req", rec.request_id), asdict(rec) | {"seq": seq})

    def reserve(
        self, digest: str, steps: Sequence[str], issue_id: str | None = None
    ) -> IssueReceipt:
        """Reserve a request before sending it, or return a matching receipt."""
        with self.reservation(digest, steps, issue_id) as receipt:
            return receipt

    @contextmanager
    def reservation(
        self, digest: str, steps: Sequence[str], issue_id: str | None
    ) -> Generator[IssueReceipt]:
        """Check conflicts before validation and persist after it succeeds."""
        spec = current_request.get()
        if spec is None:
            message = "no active journal request"
            raise JournalConflict(message)
        existing = self.receipt(spec.request_id)
        if existing is not None:
            if existing.request_digest != digest:
                message = f"request_id {spec.request_id!r} reused with different input"
                raise JournalConflict(message)
            if issue_id is not None:
                _check_revision(
                    issue_id, spec.expected_revision, existing.revisions["base"]
                )
            yield existing
            return
        key = self._key("issue", issue_id) if issue_id is not None else None
        state = (self._load(key) if key is not None else None) or {}
        current = cast("int", state.get("revision", 0))
        if state.get("active_request_id") and state.get("pending_steps"):
            pending = ", ".join(cast("list[str]", state["pending_steps"]))
            active_id = state["active_request_id"]
            message = f"issue {issue_id} has pending steps from {active_id}: {pending}"
            raise JournalConflict(message)
        expected = spec.expected_revision
        if issue_id is not None:
            _check_revision(issue_id, expected, current)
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
            status="pending" if steps else "completed",
        )
        yield rec
        self._save_receipt(rec)
        if key is not None and steps:
            state.update(active_request_id=spec.request_id, pending_steps=list(steps))
            self._save(key, state)

    def release(self, receipt: IssueReceipt, issue_id: str) -> None:
        """Drop a reservation whose first write GitHub rejected."""
        key, req = self._key("issue", issue_id), self._key("req", receipt.request_id)
        self._save(key, {**(self._load(key) or {}), "active_request_id": None})
        (self.root / f"{req}.json").unlink(missing_ok=True)

    def attempt(self, receipt: IssueReceipt) -> tuple[IssueReceipt, bool]:
        """Record that a write is about to be sent; say whether one was before."""
        if receipt.data.get("sent"):
            return receipt, True
        marked = replace(receipt, data={**receipt.data, "sent": 1})
        self._save_receipt(marked)
        return marked, False

    def advance(
        self,
        receipt: IssueReceipt,
        step: str,
        issue_id: str,
        *,
        data: Mapping[str, str | int] | None = None,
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


def _receipt_from(raw: Json) -> IssueReceipt:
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
        cast("dict[str, str | int]", raw.get("data", {})),
    )


def _check_revision(issue_id: str, expected: int | None, current: int) -> None:
    if expected not in (None, current):
        msg = f"revision conflict for {issue_id}: expected {expected}, got {current}"
        raise JournalConflict(msg)


def request_digest(operation: str, inputs: Json) -> str:
    """Hash the canonical operation and inputs stored in a receipt."""
    raw = json.dumps({"op": operation, "payload": inputs}, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@contextmanager
def write_request(
    refs: tuple[IssueRef, ...],
    operation: str,
    inputs: Mapping[str, object],
    steps: Sequence[str],
    validate: Callable[[Sequence[str]], None],
) -> Generator[tuple[IssueJournal, IssueReceipt] | None]:
    """Lock the request and affected issues through validation and pending writes."""
    active = current_request.get()
    if active is None:
        validate(steps)
        yield None
        return
    ref = refs[0]
    digest = request_digest(
        operation,
        {"issue": ref.issue_id, "input": dict(inputs), "origin": active.origin},
    )
    journal = active.journal
    issue_ids = sorted(endpoint.issue_id for endpoint in refs)
    with journal.lock_ids([f"request:{active.request_id}", *issue_ids]):
        with journal.reservation(digest, steps, ref.issue_id) as receipt:
            if receipt.pending_steps or journal.receipt(active.request_id) is None:
                validate(receipt.pending_steps)
        yield journal, receipt


def write_relationship(
    refs: tuple[IssueRef, IssueRef],
    route: tuple[str, str, str, str],
    ops: tuple[Client, str, Callable[..., None]],
    resolve: Callable[[Client, tuple[IssueRef, IssueRef], str], int],
    *,
    dry_run: bool,
) -> Json | None:
    """Resolve an endpoint and send the pending relationship mutation."""
    ref, other = refs
    api, caller, audit = ops
    operation, method, suffix, field = route
    steps = ("resolve_endpoint", operation)
    resolved: dict[str, int] = {}

    def validate(pending: Sequence[str]) -> None:
        if steps[0] in pending:
            resolved["github_id"] = resolve(api, refs, operation)

    if dry_run:
        validate(steps)
        return {field: resolved["github_id"]}
    with write_request(
        refs, operation, {"endpoint": other.issue_id}, steps, validate
    ) as state:
        journal, receipt = state or (None, None)
        if receipt is not None and not receipt.pending_steps:
            return None
        if journal is not None and receipt is not None and resolved:
            receipt = journal.advance(receipt, steps[0], ref.issue_id, data=resolved)
        github_id = (receipt.data if receipt is not None else resolved)["github_id"]
        if operation == "unlink_dependency":
            api.rest(method, f"{ref.path}{suffix}/{github_id}")
        else:
            api.rest(method, f"{ref.path}{suffix}", {field: github_id})
        audit(ref, operation, caller=caller)
        if journal is not None and receipt is not None:
            journal.advance(receipt, operation, ref.issue_id)
    return None


def apply_text_writes(
    ref: IssueRef,
    writes: Mapping[str, Json],
    ops: tuple[Client, str, Callable[..., None]],
    state: tuple[IssueJournal, IssueReceipt] | None,
) -> None:
    """Apply pending comment and close writes and advance the journal receipt."""
    api, caller, audit = ops
    journal, receipt = state or (None, None)
    for step in receipt.pending_steps if receipt is not None else writes:
        if step == "add_comment":
            api.rest("POST", f"{ref.path}/comments", writes[step])
            audit(ref, step, "pass", caller=caller)
        else:
            api.rest("PATCH", ref.path, writes[step])
            audit(ref, step, caller=caller)
        if journal is not None and receipt is not None:
            receipt = journal.advance(receipt, step, ref.issue_id)


def project_steps(fields: Mapping[str, Json] | None) -> list[str]:
    return [
        "add_to_project",
        *(f"set_project_field:{field}" for field in (fields or {})),
    ]


def _field_variables(
    project: str, item: object, fields: Mapping[str, Json] | None
) -> Iterator[Json]:
    for field_id, value in (fields or {}).items():
        yield {"project": project, "item": item, "field": field_id, "value": value}


def project_preview(
    project: str, node: object, fields: Mapping[str, Json] | None
) -> Json:
    return {
        "add_item": {
            "query": ADD_ITEM,
            "variables": {"project": project, "content": node},
        },
        "set_fields": [
            {"query": SET_FIELD, "variables": variables}
            for variables in _field_variables(
                project, "<created-project-item-id>", fields
            )
        ],
    }


def _adopt_project_item(
    api: Client, project: str, content: object, error: CalledProcessError | RuntimeError
) -> str:
    # The client wraps a GraphQL rejection in RuntimeError and chains the gh
    # failure that holds the reply body.
    errors: list[Json] = []
    with suppress(json.JSONDecodeError):
        body = getattr(error.__cause__ or error, "stdout", None) or "{}"
        if isinstance(payload := cast("object", json.loads(body)), dict):
            errors = cast("list[Json]", payload.get("errors", []))
    if not any(entry.get("type") == "UNPROCESSABLE" for entry in errors):
        raise error

    page_info: Json = {"hasNextPage": True, "endCursor": None}
    while page_info.get("hasNextPage"):
        response = api.graphql(
            _PROJECT_ITEMS, {"content": content, "cursor": page_info["endCursor"]}
        )
        node = cast("Json | None", cast("Json", response["data"])["node"]) or {}
        items = cast("Json", node.get("projectItems", {}))
        for item in cast("list[Json | None]", items.get("nodes", [])):
            if item is not None and cast("Json", item["project"])["id"] == project:
                return cast("str", item["id"])
        page_info = cast("Json", items.get("pageInfo", {}))
    raise error


def write_project(
    ref: IssueRef,
    project: str,
    fields: Mapping[str, Json] | None,
    ops: tuple[Client, str, Callable[..., None]],
    state: tuple[IssueJournal, IssueReceipt] | None = None,
) -> None:
    """Add or reuse a project item and set fields, skipping completed steps."""
    api, caller, audit = ops
    journal, receipt = state or (None, None)
    if receipt is not None and "add_to_project" in receipt.completed_steps:
        item_id = receipt.data["project_item_id"]
    else:
        content = api.rest("GET", ref.path)["node_id"]
        try:
            response = api.graphql(ADD_ITEM, {"project": project, "content": content})
        except (CalledProcessError, RuntimeError) as exc:
            item_id = _adopt_project_item(api, project, content, exc)
        else:
            data = cast("Json", response["data"])
            added = cast("Json", data["addProjectV2ItemById"])
            item_id = cast("str", cast("Json", added["item"])["id"])
        audit(ref, "add_to_project", caller=caller)
        if state is not None:
            receipt = state[0].advance(
                state[1],
                "add_to_project",
                ref.issue_id,
                data={"project_item_id": item_id},
            )
    for variables in _field_variables(project, item_id, fields):
        step = f"set_project_field:{variables['field']}"
        if receipt is not None and step in receipt.completed_steps:
            continue
        api.graphql(SET_FIELD, variables)
        audit(ref, "set_project_field", caller=caller)
        if journal is not None and receipt is not None:
            receipt = journal.advance(receipt, step, ref.issue_id)
