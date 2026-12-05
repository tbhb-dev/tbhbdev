"""Scan and audit GitHub issue and project writes."""

import fcntl
import hashlib
import json
import os
import secrets
import subprocess  # nosec B404
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from tbhbdev.content_model import Json, Refused, normalize
from tbhbdev.content_vet import check_close, format_refusal
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request.tools import find_tool, root

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Mapping, Sequence

_PLANNING_ISSUE_TYPES = frozenset({"Initiative", "Epic", "Feature"})
_LEAF_ISSUE_TYPES = frozenset({"Task", "Defect", "Chore", "Spike", "Research"})
_VAULT_ONLY_REPO = "tbhb-dev/tbhbdev"


@dataclass(frozen=True)
class IssueRef:
    owner: str
    repo: str
    number: int

    @property
    def path(self) -> str:
        return f"/repos/{self.owner}/{self.repo}/issues/{self.number}"

    @property
    def issue_id(self) -> str:
        return f"{self.owner}/{self.repo}#{self.number}"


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
    completed_steps: tuple[str, ...]
    pending_steps: tuple[str, ...]
    status: str
    data: dict[str, str]


@dataclass(frozen=True)
class _ActiveRequest:
    journal: IssueJournal
    request_id: str
    expected_revision: int | None = None
    origin: str | None = None


_CURRENT_REQUEST: ContextVar[_ActiveRequest | None] = ContextVar(
    "_CURRENT_REQUEST", default=None
)


def _issue_id(issue: IssueRef | str) -> str:
    return issue.issue_id if isinstance(issue, IssueRef) else issue


def _parse_issue_id(issue_id: str) -> IssueRef:
    repo_part, number_part = issue_id.rsplit("#", 1)
    owner, repo = repo_part.split("/", 1)
    return IssueRef(owner, repo, int(number_part))


def _digest(operation: str, payload: Json) -> str:
    canonical = json.dumps({"op": operation, "payload": payload}, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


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
            self.root = Path(
                os.environ.get("TBHBDEV_ISSUE_JOURNAL")
                or Path(base) / "tbhb/issue-journal"
            )
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)

    @staticmethod
    def _key(prefix: str, value: str) -> str:
        return f"{prefix}-{hashlib.sha256(value.encode('utf-8')).hexdigest()}"

    def _save(self, name: str, payload: Json) -> None:
        path = self.root / f"{name}.json"
        tmp = path.with_name(f".{name}.{secrets.token_hex(6)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, (json.dumps(payload, sort_keys=True) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        tmp.replace(path)

    def _load(self, name: str) -> Json | None:
        path = self.root / f"{name}.json"
        return (
            cast("Json", json.loads(path.read_text(encoding="utf-8")))
            if path.is_file()
            else None
        )

    @contextmanager
    def lock_ids(self, ids: Sequence[str]) -> Generator[None]:
        """Lock affected IDs in deterministic sorted order."""
        self.root.mkdir(parents=True, exist_ok=True)
        with ExitStack() as stack:
            for name in sorted({self._key("lock", item) for item in ids}):
                fd = os.open(self.root / f"{name}.lock", os.O_CREAT | os.O_RDWR, 0o600)
                stack.callback(os.close, fd)
                fcntl.flock(fd, fcntl.LOCK_EX)
                stack.callback(fcntl.flock, fd, fcntl.LOCK_UN)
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
        state = self._load(self._key("issue", _issue_id(issue))) or {}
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
        token = _CURRENT_REQUEST.set(
            _ActiveRequest(self, request_id, expected_revision, origin)
        )
        try:
            yield
        finally:
            _CURRENT_REQUEST.reset(token)

    def reserve(
        self,
        spec: _ActiveRequest,
        digest: str,
        issue_ids: Sequence[str],
        steps: Sequence[str],
    ) -> IssueReceipt:
        """Reserve a request before sending it, or return a matching receipt."""
        existing = self.receipt(spec.request_id)
        if existing is not None:
            if existing.request_digest != digest:
                message = f"request_id {spec.request_id!r} reused with different input"
                raise JournalConflict(message)
            return existing
        revisions: dict[str, int] = {"base": 0, "current": 0}
        if spec.expected_revision is not None:
            revisions["expected"] = spec.expected_revision
        for iid in issue_ids:
            state = self._load(self._key("issue", iid)) or {"revision": 0}
            if state.get("active_request_id") and state.get("pending_steps"):
                pending = ", ".join(cast("list[str]", state["pending_steps"]))
                active_id = state["active_request_id"]
                message = f"issue {iid} has pending steps from {active_id}: {pending}"
                raise JournalConflict(message)
            current = cast("int", state.get("revision", 0))
            revisions.update({"base": current, "current": current})
            if spec.expected_revision is not None and current != spec.expected_revision:
                exp = spec.expected_revision
                message = f"revision conflict for {iid}: expected {exp}, got {current}"
                raise JournalConflict(message)
        created = IssueReceipt(
            spec.request_id,
            issue_ids[0] if len(issue_ids) == 1 else None,
            spec.origin,
            digest,
            secrets.token_hex(16),
            revisions,
            (),
            tuple(steps),
            "pending",
            {},
        )
        self._save(
            self._key("req", spec.request_id),
            {**asdict(created), "completed_steps": [], "pending_steps": list(steps)},
        )
        for iid in issue_ids:
            state = self._load(self._key("issue", iid)) or {"revision": 0}
            self._save(
                self._key("issue", iid),
                {
                    **state,
                    "active_request_id": spec.request_id,
                    "pending_steps": list(steps),
                },
            )
        return created

    def advance(
        self,
        receipt: IssueReceipt,
        step: str,
        *,
        issue_ids: Sequence[str] = (),
        issue_id: str | None = None,
        data: Mapping[str, str] | None = None,
    ) -> IssueReceipt:
        """Record a completed step and advance revisions when all steps finish."""
        resolved_id = issue_id or receipt.issue_id
        remaining = tuple(s for s in receipt.pending_steps if s != step)
        done = not remaining
        revisions = dict(receipt.revisions)
        for target in dict.fromkeys(
            [*issue_ids, *([resolved_id] if resolved_id else [])]
        ):
            state = self._load(self._key("issue", target)) or {"revision": 0}
            if receipt.origin is not None and target == resolved_id:
                state["origin"] = receipt.origin
            if done:
                revisions["current"] = state["revision"] = (
                    cast("int", state.get("revision", 0)) + 1
                )
                state.pop("active_request_id", None)
                state.pop("pending_steps", None)
            else:
                state.update(
                    {
                        "active_request_id": receipt.request_id,
                        "pending_steps": list(remaining),
                    }
                )
            self._save(self._key("issue", target), state)
        updated = replace(
            receipt,
            issue_id=resolved_id,
            revisions=revisions,
            completed_steps=(*receipt.completed_steps, step),
            pending_steps=remaining,
            status="completed" if done else "pending",
            data={**receipt.data, **(data or {})},
        )
        self._save(
            self._key("req", updated.request_id),
            {
                **asdict(updated),
                "completed_steps": list(updated.completed_steps),
                "pending_steps": list(updated.pending_steps),
            },
        )
        return updated


class Client(Protocol):
    def rest(self, method: str, path: str, payload: Json | None = None) -> Json: ...
    def graphql(self, query: str, variables: Json) -> Json: ...


class GhClient:
    """Use gh's environment credentials and JSON on stdin."""

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        argv = ["gh", "api", "--method", method, path]
        if payload is not None:
            argv += ["--input", "-"]
        # Fixed gh command and API arguments; content is JSON on stdin.
        done = subprocess.run(  # nosec B603
            argv, input=json.dumps(payload), capture_output=True, text=True, check=True
        )
        return cast("Json", json.loads(done.stdout))

    def graphql(self, query: str, variables: Json) -> Json:
        response = self.rest(
            "POST", "graphql", {"query": query, "variables": variables}
        )
        if response.get("errors"):
            message = "GitHub GraphQL write failed"
            raise RuntimeError(message)
        return response


def _visibility(api: Client, repo: str) -> str:
    """Return ``PRIVATE`` only for an exact ``private`` answer about this repository.

    Only ``PRIVATE`` lets the scan skip the name rules. The match is exact so a
    lookalike spelling can't qualify, and the answer must name the requested
    repository exactly, with no case folding. Anything else counts as public
    and returns "".
    """
    answer = api.rest("GET", f"/repos/{repo}")
    named = answer.get("full_name") == repo
    return "PRIVATE" if named and answer.get("visibility") == "private" else ""


def _scan(text: str, what: str, visibility: str = "") -> None:
    try:
        secret_scan.scan(
            text,
            what,
            root=root(),
            gitleaks=find_tool("gitleaks", unwrapped=True),
            visibility=visibility,
        )
    except SystemExit as exc:
        raise Refused(str(exc)) from None


def _audit(
    ref: IssueRef, verb: str, scan: str = "not-needed", *, caller: str = "tbhbdev"
) -> None:
    path = Path(
        os.environ.get(
            "TBHBDEV_AUDIT_LOG",
            str(Path.home() / ".local/state/tbhb/content-audit.jsonl"),
        )
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "time": datetime.now(UTC).isoformat(),
        "verb": verb,
        "caller": caller,
        "repo": f"{ref.owner}/{ref.repo}",
        "number": ref.number,
        "scan": scan,
    }
    with path.open("a") as stream:
        stream.write(json.dumps(entry) + "\n")


def _run_journaled(
    active: _ActiveRequest | None,
    issue_ids: Sequence[str],
    spec: tuple[str, Json, Sequence[str]],
    fn: Callable[[IssueReceipt | None], None],
) -> None:
    if active is None:
        fn(None)
        return
    operation, digest_input, steps = spec
    digest = _digest(operation, digest_input)
    with active.journal.lock_ids([f"request:{active.request_id}", *issue_ids]):
        receipt = active.journal.reserve(active, digest, issue_ids, steps)
        if receipt.status != "completed":
            fn(receipt)


def create_issue(  # noqa: PLR0913 -- Public plugin interface.
    repo: str,
    title: str,
    body: str,
    *,
    issue_type: str,
    labels: Sequence[str] = (),
    fields: Mapping[str, Json] | None = None,
    project: str | None = None,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
    origin: str | None = None,
) -> IssueRef | Json:
    if repo == _VAULT_ONLY_REPO:
        message = (
            f"{_VAULT_ONLY_REPO} uses the local vault as its issue tracker; "
            "create a local issue file instead of a GitHub issue"
        )
        raise Refused(message)
    api = client if client is not None else GhClient()
    visibility = _visibility(api, repo)
    _scan(title, "issue title", visibility)
    _scan(body, "issue body", visibility)
    owner, name = repo.split("/")
    payload: Json = {
        "title": title,
        "body": body,
        "type": issue_type,
        "labels": list(labels),
    }
    if dry_run:
        if project is not None:
            return {
                "issue": payload,
                "project": _project_preview(project, "<created-issue-node-id>", fields),
            }
        return payload

    active = _CURRENT_REQUEST.get()
    if active is None:
        result = api.rest("POST", f"/repos/{repo}/issues", payload)
        ref = IssueRef(owner, name, cast("int", result["number"]))
        _audit(ref, "create_issue", "pass", caller=caller)
        if project is not None:
            add_to_project(ref, project, fields, client=api, caller=caller)
        return ref

    req = replace(active, origin=origin if origin is not None else active.origin)
    steps = ["create_issue"] + (
        ["add_to_project", *(f"set_project_field:{f}" for f in (fields or {}))]
        if project is not None
        else []
    )
    digest = _digest(
        "create_issue",
        {
            "repo": repo,
            "payload": payload,
            "project": project,
            "fields": dict(fields or {}),
            "origin": req.origin,
        },
    )
    with req.journal.lock_ids([f"request:{req.request_id}"]):
        receipt = req.journal.reserve(req, digest, (), steps)
        if receipt.status == "completed" and receipt.issue_id is not None:
            return _parse_issue_id(receipt.issue_id)
        if "create_issue" in receipt.completed_steps and receipt.issue_id is not None:
            ref = _parse_issue_id(receipt.issue_id)
        else:
            result = api.rest("POST", f"/repos/{repo}/issues", payload)
            ref = IssueRef(owner, name, cast("int", result["number"]))
            _audit(ref, "create_issue", "pass", caller=caller)
            receipt = req.journal.advance(
                receipt, "create_issue", issue_id=ref.issue_id
            )
        if project is not None:
            _run_project_steps(
                ref, project, fields, (api, caller, req.journal, receipt)
            )
        return ref


def add_comment(
    ref: IssueRef,
    text: str,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    api = client if client is not None else GhClient()
    _scan(text, "issue comment", _visibility(api, f"{ref.owner}/{ref.repo}"))
    payload: Json = {"body": text}
    if dry_run:
        return payload

    def _exec(receipt: IssueReceipt | None) -> None:
        api.rest("POST", f"{ref.path}/comments", payload)
        _audit(ref, "add_comment", "pass", caller=caller)
        if receipt is not None and (active := _CURRENT_REQUEST.get()) is not None:
            active.journal.advance(receipt, "add_comment", issue_ids=(ref.issue_id,))

    _run_journaled(
        _CURRENT_REQUEST.get(),
        (ref.issue_id,),
        ("add_comment", {"issue": ref.issue_id, "body": text}, ("add_comment",)),
        _exec,
    )
    return None


def close_issue(  # noqa: PLR0913 -- Public plugin interface.
    ref: IssueRef,
    reason: str,
    *,
    comment: str | None = None,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    state_reason = {
        "completed": "completed",
        "not-planned": "not_planned",
        "duplicate": "duplicate",
    }[reason]
    api = client if client is not None else GhClient()
    if reason == "completed":
        body = api.rest("GET", ref.path).get("body") or ""
        draft = normalize(f"# Issue\n\n{body}", object="issue", variant="", metadata={})
        if refusals := check_close(draft):
            message = "\n".join(format_refusal(refusal) for refusal in refusals)
            raise Refused(message)
    payload: Json = {"state": "closed", "state_reason": state_reason}
    if dry_run:
        if comment is not None:
            preview = add_comment(ref, comment, client=api, caller=caller, dry_run=True)
            return {"comment": preview, "issue": payload}
        return payload

    active = _CURRENT_REQUEST.get()
    if active is not None and comment is not None:
        _scan(comment, "issue comment", _visibility(api, f"{ref.owner}/{ref.repo}"))
    steps = ("add_comment", "close_issue") if comment is not None else ("close_issue",)

    def _exec(receipt: IssueReceipt | None) -> None:
        if comment is not None and (
            receipt is None or "add_comment" not in receipt.completed_steps
        ):
            if active is None:
                add_comment(ref, comment, client=api, caller=caller)
            else:
                api.rest("POST", f"{ref.path}/comments", {"body": comment})
                _audit(ref, "add_comment", "pass", caller=caller)
                if receipt is not None:
                    receipt = active.journal.advance(
                        receipt, "add_comment", issue_ids=(ref.issue_id,)
                    )
        if receipt is None or "close_issue" not in receipt.completed_steps:
            api.rest("PATCH", ref.path, payload)
            _audit(ref, "close_issue", caller=caller)
            if active is not None and receipt is not None:
                active.journal.advance(
                    receipt, "close_issue", issue_ids=(ref.issue_id,)
                )

    _run_journaled(
        active,
        (ref.issue_id,),
        (
            "close_issue",
            {"issue": ref.issue_id, "reason": reason, "comment": comment},
            steps,
        ),
        _exec,
    )
    return None


def _issue_type(issue: Json) -> str | None:
    issue_type = issue.get("type")
    if isinstance(issue_type, dict):
        name = issue_type.get("name")
        if isinstance(name, str):
            return name
    return None


def _check_link_visibility(
    parent_type: str | None, parent_vis: str, child_type: str | None, child_vis: str
) -> None:
    if parent_vis != "PRIVATE" or child_vis == "PRIVATE":
        return
    if child_type in _PLANNING_ISSUE_TYPES:
        message = f"a private parent cannot have a public {child_type} child"
    elif child_type not in _LEAF_ISSUE_TYPES:
        message = "a public child of a private parent must have a recognized issue type"
    elif parent_type != "Feature":
        message = "only a private Feature can have a public leaf child"
    else:
        return
    raise Refused(message)


def _run_relationship_write(
    first: IssueRef,
    second: IssueRef,
    verb: str,
    call: tuple[str, str, Json | None],
    context: tuple[Client, str],
) -> None:
    api, caller = context
    method, path, payload = call
    issue_ids = (first.issue_id, second.issue_id)

    def _exec(receipt: IssueReceipt | None) -> None:
        api.rest(method, path, payload)
        _audit(first, verb, caller=caller)
        if receipt is not None and (active := _CURRENT_REQUEST.get()) is not None:
            active.journal.advance(receipt, verb, issue_ids=issue_ids)

    _run_journaled(
        _CURRENT_REQUEST.get(),
        issue_ids,
        (verb, {"first": first.issue_id, "second": second.issue_id}, (verb,)),
        _exec,
    )


def link_sub_issue(
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client | None = None,
    # Mutmut's wrapper binds this default before calling a mutant.
    caller: str = "tbhbdev",  # pragma: no mutate
    dry_run: bool = False,
) -> Json | None:
    """Add a sub-issue after checking repository visibility, even in a dry run.

    The check allows links with a public parent or a private child. A private
    parent can have a public child only when the parent is a Feature and the
    child is a Task, Defect, Chore, Spike, or Research issue. The link cannot
    check whether the child's text carries private detail. The public child's
    title and body already pass the public-repository scan at creation.
    """
    api = client if client is not None else GhClient()
    issue = api.rest("GET", child.path)
    parent_issue = api.rest("GET", parent.path)
    parent_repo = f"{parent.owner}/{parent.repo}"
    child_repo = f"{child.owner}/{child.repo}"
    parent_vis = _visibility(api, parent_repo)
    child_vis = (
        parent_vis if parent_repo == child_repo else _visibility(api, child_repo)
    )
    try:
        _check_link_visibility(
            _issue_type(parent_issue), parent_vis, _issue_type(issue), child_vis
        )
    except Refused as exc:
        message = (
            f"Cannot link {child_repo}#{child.number} "
            f"under {parent_repo}#{parent.number}: {exc}"
        )
        raise Refused(message) from exc
    payload = {"sub_issue_id": issue["id"]}
    if dry_run:
        return payload
    _run_relationship_write(
        parent,
        child,
        "link_sub_issue",
        ("POST", f"{parent.path}/sub_issues", payload),
        (api, caller),
    )
    return None


def unlink_sub_issue(
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Remove a child from its parent issue."""
    api = client if client is not None else GhClient()
    issue = api.rest("GET", child.path)
    payload = {"sub_issue_id": issue["id"]}
    if dry_run:
        return payload
    _run_relationship_write(
        parent,
        child,
        "unlink_sub_issue",
        ("DELETE", f"{parent.path}/sub_issue", payload),
        (api, caller),
    )
    return None


def link_dependency(
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Add a blocker to an issue."""
    api = client if client is not None else GhClient()
    issue = api.rest("GET", blocker.path)
    payload = {"issue_id": issue["id"]}
    if dry_run:
        return payload
    _run_relationship_write(
        blocked,
        blocker,
        "link_dependency",
        ("POST", f"{blocked.path}/dependencies/blocked_by", payload),
        (api, caller),
    )
    return None


def unlink_dependency(
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Remove a blocker from an issue."""
    api = client if client is not None else GhClient()
    issue_id = api.rest("GET", blocker.path)["id"]
    if dry_run:
        return {"issue_id": issue_id}
    _run_relationship_write(
        blocked,
        blocker,
        "unlink_dependency",
        ("DELETE", f"{blocked.path}/dependencies/blocked_by/{issue_id}", None),
        (api, caller),
    )
    return None


ADD_ITEM = """mutation($project: ID!, $content: ID!) {
  addProjectV2ItemById(input: {projectId: $project, contentId: $content}) {
    item { id }
  }
}"""
SET_FIELD = """mutation($project: ID!, $item: ID!, $field: ID!,
                       $value: ProjectV2FieldValue!) {
  updateProjectV2ItemFieldValue(input: {
    projectId: $project, itemId: $item, fieldId: $field, value: $value
  }) { projectV2Item { id } }
}"""


def _project_preview(
    project: str, content: object, fields: Mapping[str, Json] | None
) -> Json:
    return {
        "add_item": {
            "query": ADD_ITEM,
            "variables": {"project": project, "content": content},
        },
        "set_fields": [
            {
                "query": SET_FIELD,
                "variables": {
                    "project": project,
                    "item": "<created-project-item-id>",
                    "field": field,
                    "value": value,
                },
            }
            for field, value in (fields or {}).items()
        ],
    }


def _run_project_steps(
    ref: IssueRef,
    project: str,
    fields: Mapping[str, Json] | None,
    context: tuple[Client, str, IssueJournal | None, IssueReceipt | None],
) -> None:
    api, caller, journal, receipt = context
    if receipt is not None and "add_to_project" in receipt.completed_steps:
        item_id = receipt.data["project_item_id"]
    else:
        issue = api.rest("GET", ref.path)
        variables = {"project": project, "content": issue["node_id"]}
        response = api.graphql(ADD_ITEM, variables)
        _audit(ref, "add_to_project", caller=caller)
        data = cast("Json", response["data"])
        added = cast("Json", data["addProjectV2ItemById"])
        item = cast("Json", added["item"])
        item_id = cast("str", item["id"])
        if journal is not None and receipt is not None:
            receipt = journal.advance(
                receipt,
                "add_to_project",
                issue_ids=(ref.issue_id,),
                data={"project_item_id": item_id},
            )
    for field, value in (fields or {}).items():
        step = f"set_project_field:{field}"
        if receipt is not None and step in receipt.completed_steps:
            continue
        api.graphql(
            SET_FIELD,
            {"project": project, "item": item_id, "field": field, "value": value},
        )
        _audit(ref, "set_project_field", caller=caller)
        if journal is not None and receipt is not None:
            receipt = journal.advance(receipt, step, issue_ids=(ref.issue_id,))


def add_to_project(  # noqa: PLR0913 -- Public plugin interface.
    ref: IssueRef,
    project: str,
    fields: Mapping[str, Json] | None = None,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Accept a project node ID and field IDs mapped to GraphQL field values."""
    api = client if client is not None else GhClient()
    if dry_run:
        issue = api.rest("GET", ref.path)
        return _project_preview(project, issue["node_id"], fields)
    active = _CURRENT_REQUEST.get()
    steps = ["add_to_project", *(f"set_project_field:{f}" for f in (fields or {}))]
    _run_journaled(
        active,
        (ref.issue_id,),
        (
            "add_to_project",
            {"issue": ref.issue_id, "project": project, "fields": dict(fields or {})},
            steps,
        ),
        lambda receipt: _run_project_steps(
            ref,
            project,
            fields,
            (api, caller, active.journal if active else None, receipt),
        ),
    )
    return None
