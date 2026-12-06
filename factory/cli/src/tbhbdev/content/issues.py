"""Scan and audit GitHub issue and project writes."""

import hashlib
import json
import os
import subprocess  # nosec B404
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from tbhbdev.content import issue_journal
from tbhbdev.content_model import Json, Refused, normalize
from tbhbdev.content_vet import check_close, format_refusal
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request.tools import find_tool, root

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

IssueJournal = issue_journal.IssueJournal
IssueReceipt = issue_journal.IssueReceipt
JournalConflict = issue_journal.JournalConflict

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


def _parse_issue_id(issue_id: str) -> IssueRef:
    repo_part, number_part = issue_id.rsplit("#", 1)
    owner, repo = repo_part.split("/", 1)
    return IssueRef(owner, repo, int(number_part))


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


def _post_issue(api: Client, repo: str, payload: Json, caller: str) -> IssueRef:
    owner, name = repo.split("/")
    result = api.rest("POST", f"/repos/{repo}/issues", payload)
    ref = IssueRef(owner, name, cast("int", result["number"]))
    _audit(ref, "create_issue", "pass", caller=caller)
    return ref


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

    active = issue_journal.current_request.get()
    if active is None:
        ref = _post_issue(api, repo, payload, caller)
        if project is not None:
            add_to_project(ref, project, fields, client=api, caller=caller)
        return ref

    project_steps = [
        "add_to_project",
        *(f"set_project_field:{f}" for f in (fields or {})),
    ]
    steps = ["create_issue", *(project_steps if project is not None else [])]
    inputs: Json = {
        "repo": repo,
        "payload": payload,
        "project": project,
        "fields": dict(fields or {}),
        "origin": active.origin,
    }
    canonical = json.dumps({"op": "create_issue", "payload": inputs}, sort_keys=True)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    journal = active.journal
    with journal.lock_ids([f"request:{active.request_id}"]):
        receipt = journal.reserve(digest, steps)
        if receipt.issue_id is None:
            ref = _post_issue(api, repo, payload, caller)
            receipt = journal.advance(receipt, "create_issue", ref.issue_id)
        else:
            ref = _parse_issue_id(receipt.issue_id)
        if project is not None and receipt.pending_steps:
            _run_project_steps(ref, project, fields, (api, caller, journal, receipt))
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
    api.rest("POST", f"{ref.path}/comments", payload)
    _audit(ref, "add_comment", "pass", caller=caller)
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
    if comment is not None:
        preview = add_comment(ref, comment, client=api, caller=caller, dry_run=dry_run)
        if dry_run:
            return {"comment": preview, "issue": payload}
    if dry_run:
        return payload
    api.rest("PATCH", ref.path, payload)
    _audit(ref, "close_issue", caller=caller)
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
    api.rest("POST", f"{parent.path}/sub_issues", payload)
    _audit(parent, "link_sub_issue", caller=caller)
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
    api.rest("DELETE", f"{parent.path}/sub_issue", payload)
    _audit(parent, "unlink_sub_issue", caller=caller)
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
    api.rest("POST", f"{blocked.path}/dependencies/blocked_by", payload)
    _audit(blocked, "link_dependency", caller=caller)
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
    api.rest("DELETE", f"{blocked.path}/dependencies/blocked_by/{issue_id}")
    _audit(blocked, "unlink_dependency", caller=caller)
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
        item_id = cast("str", cast("Json", added["item"])["id"])
        if journal is not None and receipt is not None:
            receipt = journal.advance(
                receipt,
                "add_to_project",
                ref.issue_id,
                data={"project_item_id": item_id},
            )
    for field_id, value in (fields or {}).items():
        step = f"set_project_field:{field_id}"
        if receipt is not None and step in receipt.completed_steps:
            continue
        api.graphql(
            SET_FIELD,
            {"project": project, "item": item_id, "field": field_id, "value": value},
        )
        _audit(ref, "set_project_field", caller=caller)
        if journal is not None and receipt is not None:
            receipt = journal.advance(receipt, step, ref.issue_id)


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
    _run_project_steps(ref, project, fields, (api, caller, None, None))
    return None
