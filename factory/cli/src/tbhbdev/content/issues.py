"""Scan and audit GitHub issue and project writes."""

import fcntl
import hashlib
import json
import os
import secrets
import subprocess  # nosec B404
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from tbhbdev.content_model import Json, Refused, normalize
from tbhbdev.content_vet import check_close, format_refusal
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request.tools import find_tool, root

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping, Sequence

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
        self._ensure_dirs()

    def _ensure_dirs(self) -> None:
        for sub in ("", "requests", "issues", "locks"):
            directory = self.root / sub if sub else self.root
            directory.mkdir(parents=True, exist_ok=True)
            directory.chmod(0o700)

    @staticmethod
    def _key(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    @staticmethod
    def _write_json(path: Path, payload: Json) -> None:
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, (json.dumps(payload, sort_keys=True) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        tmp.replace(path)

    @staticmethod
    def _read_json(path: Path) -> Json | None:
        return (
            cast("Json", json.loads(path.read_text(encoding="utf-8")))
            if path.is_file()
            else None
        )

    @contextmanager
    def lock_ids(self, ids: Sequence[str]) -> Generator[None]:
        """Lock affected IDs in deterministic sorted order."""
        self._ensure_dirs()
        with ExitStack() as stack:
            for name in sorted({f"{self._key(item)}.lock" for item in ids}):
                fd = os.open(self.root / "locks" / name, os.O_CREAT | os.O_RDWR, 0o600)
                stack.callback(os.close, fd)
                fcntl.flock(fd, fcntl.LOCK_EX)
                stack.callback(fcntl.flock, fd, fcntl.LOCK_UN)
            yield

    def receipt(self, request_id: str) -> IssueReceipt | None:
        """Load a persisted receipt by request ID."""
        raw = self._read_json(self.root / "requests" / f"{self._key(request_id)}.json")
        if raw is None:
            return None
        return IssueReceipt(
            request_id=cast("str", raw["request_id"]),
            issue_id=cast("str | None", raw.get("issue_id")),
            origin=cast("str | None", raw.get("origin")),
            request_digest=cast("str", raw["request_digest"]),
            opaque_marker=cast("str", raw["opaque_marker"]),
            revisions=cast("dict[str, int]", raw["revisions"]),
            completed_steps=tuple(cast("list[str]", raw["completed_steps"])),
            pending_steps=tuple(cast("list[str]", raw["pending_steps"])),
            status=cast("str", raw["status"]),
            data=cast("dict[str, str]", raw.get("data", {})),
        )

    def _save_receipt(self, receipt: IssueReceipt) -> None:
        self._write_json(
            self.root / "requests" / f"{self._key(receipt.request_id)}.json",
            {
                "request_id": receipt.request_id,
                "issue_id": receipt.issue_id,
                "origin": receipt.origin,
                "request_digest": receipt.request_digest,
                "opaque_marker": receipt.opaque_marker,
                "revisions": receipt.revisions,
                "completed_steps": list(receipt.completed_steps),
                "pending_steps": list(receipt.pending_steps),
                "status": receipt.status,
                "data": receipt.data,
            },
        )

    def _issue_state(self, issue_id: str) -> Json:
        return self._read_json(
            self.root / "issues" / f"{self._key(issue_id)}.json"
        ) or {"revision": 0}

    def origin_of(self, issue: IssueRef | str) -> str | None:
        """Return the recorded origin for an issue ID, or None."""
        return cast("str | None", self._issue_state(_issue_id(issue)).get("origin"))

    def reserve(  # noqa: PLR0913 -- Internal journal reservation.
        self,
        request_id: str,
        digest: str,
        issue_ids: Sequence[str],
        steps: Sequence[str],
        *,
        origin: str | None = None,
        expected_revision: int | None = None,
    ) -> IssueReceipt:
        """Reserve a request before sending it, or return a matching receipt."""
        existing = self.receipt(request_id)
        if existing is not None:
            if existing.request_digest != digest:
                message = f"request_id {request_id!r} reused with different input"
                raise JournalConflict(message)
            return existing
        revisions: dict[str, int] = {"base": 0, "current": 0}
        if expected_revision is not None:
            revisions["expected"] = expected_revision
        for issue_id in issue_ids:
            state = self._issue_state(issue_id)
            if state.get("active_request_id") and state.get("pending_steps"):
                pending = ", ".join(cast("list[str]", state["pending_steps"]))
                active_id = state["active_request_id"]
                message = (
                    f"issue {issue_id} has pending steps from {active_id}: {pending}"
                )
                raise JournalConflict(message)
            current = cast("int", state.get("revision", 0))
            revisions.update({"base": current, "current": current})
            if expected_revision is not None and current != expected_revision:
                message = (
                    f"revision conflict for {issue_id}: "
                    f"expected {expected_revision}, got {current}"
                )
                raise JournalConflict(message)
        created = IssueReceipt(
            request_id=request_id,
            issue_id=issue_ids[0] if len(issue_ids) == 1 else None,
            origin=origin,
            request_digest=digest,
            opaque_marker=secrets.token_hex(16),
            revisions=revisions,
            completed_steps=(),
            pending_steps=tuple(steps),
            status="pending",
            data={},
        )
        self._save_receipt(created)
        for issue_id in issue_ids:
            state = self._issue_state(issue_id)
            state.update(
                {"active_request_id": request_id, "pending_steps": list(steps)}
            )
            self._write_json(
                self.root / "issues" / f"{self._key(issue_id)}.json", state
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
            state = self._issue_state(target)
            if receipt.origin is not None and target == resolved_id:
                state["origin"] = receipt.origin
            if done:
                next_rev = cast("int", state.get("revision", 0)) + 1
                state["revision"] = next_rev
                state.pop("active_request_id", None)
                state.pop("pending_steps", None)
                revisions["current"] = next_rev
            else:
                state.update(
                    {
                        "active_request_id": receipt.request_id,
                        "pending_steps": list(remaining),
                    }
                )
            self._write_json(self.root / "issues" / f"{self._key(target)}.json", state)
        updated = replace(
            receipt,
            issue_id=resolved_id,
            revisions=revisions,
            completed_steps=(*receipt.completed_steps, step),
            pending_steps=remaining,
            status="completed" if done else "pending",
            data={**receipt.data, **(data or {})},
        )
        self._save_receipt(updated)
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


def _active_journal(
    journal: IssueJournal | None, request_id: str | None
) -> IssueJournal | None:
    if journal is not None:
        return journal
    if request_id is not None:
        return IssueJournal()
    return None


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
    journal: IssueJournal | None = None,
    request_id: str | None = None,
    expected_revision: int | None = None,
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

    active = _active_journal(journal, request_id)
    if active is None or request_id is None:
        result = api.rest("POST", f"/repos/{repo}/issues", payload)
        ref = IssueRef(owner, name, cast("int", result["number"]))
        _audit(ref, "create_issue", "pass", caller=caller)
        if project is not None:
            add_to_project(ref, project, fields, client=api, caller=caller)
        return ref

    steps = ["create_issue"]
    if project is not None:
        steps.extend(
            ["add_to_project", *(f"set_project_field:{f}" for f in (fields or {}))]
        )
    digest = _digest(
        "create_issue",
        {
            "repo": repo,
            "payload": payload,
            "project": project,
            "fields": dict(fields or {}),
            "origin": origin,
        },
    )
    with active.lock_ids([f"request:{request_id}"]):
        receipt = active.reserve(
            request_id,
            digest,
            (),
            steps,
            origin=origin,
            expected_revision=expected_revision,
        )
        if receipt.status == "completed" and receipt.issue_id is not None:
            return _parse_issue_id(receipt.issue_id)
        if "create_issue" in receipt.completed_steps and receipt.issue_id is not None:
            ref = _parse_issue_id(receipt.issue_id)
        else:
            result = api.rest("POST", f"/repos/{repo}/issues", payload)
            ref = IssueRef(owner, name, cast("int", result["number"]))
            _audit(ref, "create_issue", "pass", caller=caller)
            receipt = active.advance(receipt, "create_issue", issue_id=ref.issue_id)
        if project is not None:
            _run_project_steps(
                ref,
                project,
                fields,
                api=api,
                caller=caller,
                journal=active,
                receipt=receipt,
            )
        return ref


def add_comment(  # noqa: PLR0913 -- Public plugin interface.
    ref: IssueRef,
    text: str,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
    journal: IssueJournal | None = None,
    request_id: str | None = None,
    expected_revision: int | None = None,
) -> Json | None:
    api = client if client is not None else GhClient()
    _scan(text, "issue comment", _visibility(api, f"{ref.owner}/{ref.repo}"))
    payload: Json = {"body": text}
    if dry_run:
        return payload
    active = _active_journal(journal, request_id)
    if active is None or request_id is None:
        api.rest("POST", f"{ref.path}/comments", payload)
        _audit(ref, "add_comment", "pass", caller=caller)
        return None
    digest = _digest("add_comment", {"issue": ref.issue_id, "body": text})
    with active.lock_ids([f"request:{request_id}", ref.issue_id]):
        receipt = active.reserve(
            request_id,
            digest,
            (ref.issue_id,),
            ("add_comment",),
            expected_revision=expected_revision,
        )
        if receipt.status != "completed":
            api.rest("POST", f"{ref.path}/comments", payload)
            _audit(ref, "add_comment", "pass", caller=caller)
            active.advance(receipt, "add_comment", issue_ids=(ref.issue_id,))
    return None


def close_issue(  # noqa: PLR0913 -- Public plugin interface.
    ref: IssueRef,
    reason: str,
    *,
    comment: str | None = None,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
    journal: IssueJournal | None = None,
    request_id: str | None = None,
    expected_revision: int | None = None,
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

    active = _active_journal(journal, request_id)
    if active is None or request_id is None:
        if comment is not None:
            add_comment(ref, comment, client=api, caller=caller)
        api.rest("PATCH", ref.path, payload)
        _audit(ref, "close_issue", caller=caller)
        return None

    if comment is not None:
        _scan(comment, "issue comment", _visibility(api, f"{ref.owner}/{ref.repo}"))
    steps = ("add_comment", "close_issue") if comment is not None else ("close_issue",)
    digest = _digest(
        "close_issue", {"issue": ref.issue_id, "reason": reason, "comment": comment}
    )
    with active.lock_ids([f"request:{request_id}", ref.issue_id]):
        receipt = active.reserve(
            request_id,
            digest,
            (ref.issue_id,),
            steps,
            expected_revision=expected_revision,
        )
        if receipt.status == "completed":
            return None
        if comment is not None and "add_comment" not in receipt.completed_steps:
            api.rest("POST", f"{ref.path}/comments", {"body": comment})
            _audit(ref, "add_comment", "pass", caller=caller)
            receipt = active.advance(receipt, "add_comment", issue_ids=(ref.issue_id,))
        if "close_issue" not in receipt.completed_steps:
            api.rest("PATCH", ref.path, payload)
            _audit(ref, "close_issue", caller=caller)
            active.advance(receipt, "close_issue", issue_ids=(ref.issue_id,))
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


def _run_relationship_write(  # noqa: PLR0913 -- Shared relationship journal helper.
    first: IssueRef,
    second: IssueRef,
    *,
    verb: str,
    method: str,
    path: str,
    payload: Json | None,
    api: Client,
    caller: str,
    journal: IssueJournal | None,
    request_id: str | None,
    expected_revision: int | None,
) -> None:
    active = _active_journal(journal, request_id)
    if active is None or request_id is None:
        api.rest(method, path, payload)
        _audit(first, verb, caller=caller)
        return
    issue_ids = (first.issue_id, second.issue_id)
    digest = _digest(verb, {"first": first.issue_id, "second": second.issue_id})
    with active.lock_ids([f"request:{request_id}", *issue_ids]):
        receipt = active.reserve(
            request_id,
            digest,
            issue_ids,
            (verb,),
            expected_revision=expected_revision,
        )
        if receipt.status == "completed":
            return
        api.rest(method, path, payload)
        _audit(first, verb, caller=caller)
        active.advance(receipt, verb, issue_ids=issue_ids)


def link_sub_issue(  # noqa: PLR0913 -- Public plugin interface.
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client | None = None,
    # Mutmut's wrapper binds this default before calling a mutant.
    caller: str = "tbhbdev",  # pragma: no mutate
    dry_run: bool = False,
    journal: IssueJournal | None = None,
    request_id: str | None = None,
    expected_revision: int | None = None,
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
        verb="link_sub_issue",
        method="POST",
        path=f"{parent.path}/sub_issues",
        payload=payload,
        api=api,
        caller=caller,
        journal=journal,
        request_id=request_id,
        expected_revision=expected_revision,
    )
    return None


def unlink_sub_issue(  # noqa: PLR0913 -- Public plugin interface.
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
    journal: IssueJournal | None = None,
    request_id: str | None = None,
    expected_revision: int | None = None,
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
        verb="unlink_sub_issue",
        method="DELETE",
        path=f"{parent.path}/sub_issue",
        payload=payload,
        api=api,
        caller=caller,
        journal=journal,
        request_id=request_id,
        expected_revision=expected_revision,
    )
    return None


def link_dependency(  # noqa: PLR0913 -- Public plugin interface.
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
    journal: IssueJournal | None = None,
    request_id: str | None = None,
    expected_revision: int | None = None,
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
        verb="link_dependency",
        method="POST",
        path=f"{blocked.path}/dependencies/blocked_by",
        payload=payload,
        api=api,
        caller=caller,
        journal=journal,
        request_id=request_id,
        expected_revision=expected_revision,
    )
    return None


def unlink_dependency(  # noqa: PLR0913 -- Public plugin interface.
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
    journal: IssueJournal | None = None,
    request_id: str | None = None,
    expected_revision: int | None = None,
) -> Json | None:
    """Remove a blocker from an issue."""
    api = client if client is not None else GhClient()
    issue_id = api.rest("GET", blocker.path)["id"]
    if dry_run:
        return {"issue_id": issue_id}
    _run_relationship_write(
        blocked,
        blocker,
        verb="unlink_dependency",
        method="DELETE",
        path=f"{blocked.path}/dependencies/blocked_by/{issue_id}",
        payload=None,
        api=api,
        caller=caller,
        journal=journal,
        request_id=request_id,
        expected_revision=expected_revision,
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


def _run_project_steps(  # noqa: PLR0913 -- Shared project write helper.
    ref: IssueRef,
    project: str,
    fields: Mapping[str, Json] | None,
    *,
    api: Client,
    caller: str,
    journal: IssueJournal | None = None,
    receipt: IssueReceipt | None = None,
) -> None:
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
            {
                "project": project,
                "item": item_id,
                "field": field,
                "value": value,
            },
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
    journal: IssueJournal | None = None,
    request_id: str | None = None,
    expected_revision: int | None = None,
) -> Json | None:
    """Accept a project node ID and field IDs mapped to GraphQL field values."""
    api = client if client is not None else GhClient()
    if dry_run:
        issue = api.rest("GET", ref.path)
        return _project_preview(project, issue["node_id"], fields)
    active = _active_journal(journal, request_id)
    if active is None or request_id is None:
        _run_project_steps(ref, project, fields, api=api, caller=caller)
        return None
    steps = ["add_to_project", *(f"set_project_field:{f}" for f in (fields or {}))]
    digest = _digest(
        "add_to_project",
        {"issue": ref.issue_id, "project": project, "fields": dict(fields or {})},
    )
    with active.lock_ids([f"request:{request_id}", ref.issue_id]):
        receipt = active.reserve(
            request_id,
            digest,
            (ref.issue_id,),
            steps,
            expected_revision=expected_revision,
        )
        if receipt.status == "completed":
            return None
        _run_project_steps(
            ref,
            project,
            fields,
            api=api,
            caller=caller,
            journal=active,
            receipt=receipt,
        )
    return None
