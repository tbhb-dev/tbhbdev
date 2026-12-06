"""Scan and audit GitHub issue and project writes."""

import json
import os
import re
import subprocess  # nosec B404
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from html import unescape
from itertools import count
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast
from urllib.parse import unquote

from tbhbdev.content import issue_journal
from tbhbdev.content_model import Json, Refused, normalize
from tbhbdev.content_vet import check_close, format_refusal
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request.tools import find_tool, root

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

type ProjectFields = Mapping[str, Json]

PAGE_SIZE = 100
ADD_ITEM = issue_journal.ADD_ITEM
SET_FIELD = issue_journal.SET_FIELD

_PLANNING_ISSUE_TYPES = frozenset({"Initiative", "Epic", "Feature"})
_LEAF_ISSUE_TYPES = frozenset({"Task", "Defect", "Chore", "Spike", "Research"})
_VAULT_ONLY_REPO = "tbhb-dev/tbhbdev"
_PRIVATE_PATH = re.compile(
    r"(?<![\w.-])(?:(?:Decisions|Reports|Designs|Plans|Issues)[\\/]"
    r"|(?:\.bazel_env|\.local[\\/](?:bin|share[\\/](?:mise|tbhbdev)"
    r"|state[\\/](?:tbhbdev|tbhb)))(?![\w.-]))"
)
_REPO_REFERENCE = re.compile(
    r"(?<![\w./-])(?:https?://github\.com/)?(?P<repo>[a-z0-9-]+/[a-z0-9_.-]+)"
    r"(?:#[0-9]+\b|/(?:issues|pull|actions)(?![\w.-]))",
    re.IGNORECASE,
)
_FRONTMATTER = re.compile(
    r"\A(---\r?\n)(.*?)(?=^---[ \t]*(?:\r?\n|$))", re.MULTILINE | re.DOTALL
)
_ORIGIN = re.compile(
    r"""^(?:origin|"origin"|'origin'):[^\n]*(?:\n[ \t][^\n]*)*\n?""", re.MULTILINE
)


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
        payload: Json = {"query": query, "variables": variables}
        response = self.rest("POST", "graphql", payload)
        if response.get("errors"):
            message = "GitHub GraphQL write failed"
            raise RuntimeError(message)
        return response


def _visibility(api: Client, repo: str) -> str:
    """Require GitHub to confirm the exact repository and its visibility."""
    answer = api.rest("GET", f"/repos/{repo}")
    visibility = answer.get("visibility")
    known = ("public", "internal", "private")
    if answer.get("full_name") == repo and visibility in known:
        return cast("str", visibility).upper()
    message = "cannot confirm issue repository visibility"
    raise Refused(message)


def _scan(text: str, what: str, visibility: str) -> None:
    try:
        secret_scan.scan(
            text,
            what,
            root=root(),
            gitleaks=find_tool("gitleaks", unwrapped=True),
            visibility=visibility,
        )
    except secret_scan.FindingRefusal as exc:
        raise Refused(str(exc)) from None
    except SystemExit, OSError, UnicodeError, subprocess.TimeoutExpired:
        message = f"cannot scan {what} for secrets"
        raise Refused(message) from None


def _outgoing_body(text: str) -> str:
    """Remove source-only frontmatter while keeping the remaining text as written."""
    return _FRONTMATTER.sub(lambda match: match[1] + _ORIGIN.sub("", match[2]), text)


def _check_text(
    api: Client, text: str, what: str, visibility: str, *, repo: str = ""
) -> None:
    _scan(text, what, visibility)
    decoded = unquote(unescape(text))
    if visibility != "PRIVATE" and _PRIVATE_PATH.search(decoded):
        message = (
            f"refusing {what}: private path. Keep the draft for a private destination."
        )
        raise Refused(message)
    references = {match["repo"] for match in _REPO_REFERENCE.finditer(decoded)}
    for reference in sorted(references - {repo}):
        with suppress(Refused, OSError, ValueError, subprocess.CalledProcessError):
            if _visibility(api, reference) == "PUBLIC":
                continue
        message = (
            f"refusing {what}: cannot confirm that a repository reference "
            "is public. Keep the draft for its private destination."
        )
        raise Refused(message)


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


def create_issue(  # noqa: PLR0913 -- Public plugin interface.
    repo: str,
    title: str,
    body: str,
    *,
    issue_type: str,
    labels: Sequence[str] = (),
    fields: ProjectFields | None = None,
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
    body = _outgoing_body(body)
    labels = list(labels)
    for text, what in (
        (title, "issue title"),
        (body, "issue body"),
        (issue_type, "issue type"),
        *((label, "issue label") for label in labels),
    ):
        _check_text(api, text, what, visibility, repo=repo)
    if project is not None and fields:
        _check_project_fields(api, project, fields)
    payload: Json = {
        "title": title,
        "body": body,
        "type": issue_type,
        "labels": labels,
    }
    if dry_run:
        if project is not None:
            return {
                "issue": payload,
                "project": issue_journal.project_preview(
                    project, "<created-issue-node-id>", fields
                ),
            }
        return payload
    return issue_journal.create_issue(
        (api, repo, payload, caller),
        (project, fields),
        (IssueRef, _audit),
    )


def create_marker(opaque_marker: str) -> str:
    """Render the receipt's opaque marker as the body line recovery searches for."""
    return f"<!-- tbhbdev-create:{opaque_marker} -->"


def _marked_issues(api: Client, repo: str, marker: str) -> list[Json]:
    """Page every issue, open and closed, and keep those with the exact marker."""
    found: list[Json] = []
    for page in count(1):
        path = f"/repos/{repo}/issues?state=all&per_page={PAGE_SIZE}&page={page}"
        try:
            items = cast("object", api.rest("GET", path))
        except OSError, ValueError, subprocess.CalledProcessError:
            message = f"incomplete issue read at page {page}; not recovering"
            raise Refused(message) from None
        if not isinstance(items, list):
            message = f"incomplete issue read at page {page}; not recovering"
            raise Refused(message)
        found += [
            item
            for item in cast("list[Json]", items)
            if "pull_request" not in item
            and marker in str(item.get("body") or "").splitlines()
        ]
        if len(items) < PAGE_SIZE:
            return found
    raise AssertionError  # pragma: no cover -- count() never ends


def recover_create(
    journal: issue_journal.IssueJournal,
    request_id: str,
    repo: str,
    *,
    never_created: bool = False,
    client: Client | None = None,
) -> IssueRef | None:
    """Find the issue a lost create response may have made, by the receipt marker.

    Returns the issue, recording its ID in the receipt when it was missing. It
    returns None only when no issue carries the marker and `never_created` says
    the caller has proof that the first create never happened; the caller may
    then retry. Any other uncertainty raises Refused and changes nothing.
    """
    api = client if client is not None else GhClient()
    with journal.lock_ids([f"request:{request_id}"]):
        receipt = journal.receipt(request_id)
        if receipt is None:
            message = f"no receipt for request {request_id!r}"
            raise Refused(message)
        matches = _marked_issues(api, repo, create_marker(receipt.opaque_marker))
        if len(matches) > 1:
            message = f"more than one issue carries the marker for {request_id!r}"
            raise Refused(message)
        if not matches:
            if receipt.issue_id is not None:
                message = f"no issue carries the marker for {receipt.issue_id}"
                raise Refused(message)
            if never_created:
                return None
            message = "cannot retry the create without proof it never happened"
            raise Refused(message)
        owner, name = repo.split("/")
        number, node = matches[0].get("number"), matches[0].get("node_id")
        if not isinstance(number, int) or not isinstance(node, str) or not node:
            message = "the marked issue has no number or node ID"
            raise Refused(message)
        ref = IssueRef(owner, name, number)
        if receipt.issue_id not in (None, ref.issue_id):
            message = f"receipt ID {receipt.issue_id} conflicts with {ref.issue_id}"
            raise Refused(message)
        if api.rest("GET", ref.path).get("node_id") != node:
            message = f"cannot verify node ID of {ref.issue_id}"
            raise Refused(message)
        if receipt.issue_id is None:
            journal.advance(receipt, "create_issue", ref.issue_id)
            saved = journal.receipt(request_id)
            if saved is None or saved.issue_id != ref.issue_id:
                message = f"cannot read back {ref.issue_id} from the receipt"
                raise Refused(message)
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
    return _write_text(ref, (api, caller), text, None, dry_run=dry_run)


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
    return _write_text(ref, (api, caller), comment, state_reason, dry_run=dry_run)


def _check_completed_close(api: Client, ref: IssueRef) -> None:
    body = api.rest("GET", ref.path).get("body") or ""
    draft = normalize(f"# Issue\n\n{body}", object="issue", variant="", metadata={})
    if refusals := check_close(draft):
        message = "\n".join(format_refusal(refusal) for refusal in refusals)
        raise Refused(message)


def _write_text(
    ref: IssueRef,
    context: tuple[Client, str],
    comment: str | None,
    state_reason: str | None,
    *,
    dry_run: bool,
) -> Json | None:
    api, _ = context
    writes: dict[str, Json] = {}
    if comment is not None:
        comment = _outgoing_body(comment)
        writes["add_comment"] = {"body": comment}
    if state_reason is not None:
        writes["close_issue"] = {"state": "closed", "state_reason": state_reason}

    def validate(pending: Sequence[str]) -> None:
        # The initial close check covers both steps in a close receipt.
        if state_reason == "completed" and len(pending) == len(writes):
            _check_completed_close(api, ref)
        if comment is not None and "add_comment" in pending:
            repo = f"{ref.owner}/{ref.repo}"
            _check_text(
                api, comment, "issue comment", _visibility(api, repo), repo=repo
            )

    if dry_run:
        validate(tuple(writes))
        if comment is not None and state_reason is not None:
            return {"comment": writes["add_comment"], "issue": writes["close_issue"]}
        return next(iter(writes.values()))
    with issue_journal.write_request(
        ref, "write_text", writes, tuple(writes), validate
    ) as state:
        issue_journal.apply_text_writes(ref, writes, (*context, _audit), state)
    return None


def _issue_type(issue: Json) -> str | None:
    issue_type = issue.get("type")
    name = issue_type.get("name") if isinstance(issue_type, dict) else None
    return name if isinstance(name, str) else None


def _check_sub_issue(
    parent_type: str | None, parent_vis: str, child_type: str | None, child_vis: str
) -> None:
    if child_type == "Research" and parent_type != "Epic":
        message = "Research can only have an Epic parent"
        raise Refused(message)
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
    """Check issue types and repository visibility before adding a sub-issue.

    Research requires an Epic parent. The visibility check allows links with
    a public parent or a private child. A private parent can have a public
    child only when the parent is a Feature and the child is a Task, Defect,
    Chore, or Spike. These checks apply in dry runs. The link cannot check
    whether the child's text carries private detail. The public child's title
    and body already pass the public-repository scan at creation.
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
        _check_sub_issue(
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


_PROJECT_VISIBILITY = """query($project: ID!) {
  node(id: $project) { ... on ProjectV2 { id public } }
}"""


def _check_project_fields(api: Client, project: str, fields: ProjectFields) -> None:
    response = api.graphql(_PROJECT_VISIBILITY, {"project": project})
    data = response.get("data")
    node = data.get("node") if isinstance(data, dict) else None
    record = node if isinstance(node, dict) else {}
    public = record.get("public")
    if record.get("id") != project or not isinstance(public, bool):
        message = "cannot confirm issue project visibility"
        raise Refused(message)
    visibility = "PUBLIC" if public else "PRIVATE"
    for field in fields.values():
        if isinstance(value := field.get("text"), str):
            _check_text(api, value, "issue project field", visibility)


def add_to_project(  # noqa: PLR0913 -- Public plugin interface.
    ref: IssueRef,
    project: str,
    fields: ProjectFields | None = None,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Accept a project node ID and field IDs mapped to GraphQL field values."""
    api = client if client is not None else GhClient()

    def validate(_pending: Sequence[str]) -> None:
        if fields:
            _check_project_fields(api, project, fields)

    steps = issue_journal.project_steps(fields)
    if dry_run:
        validate(steps)
        issue = api.rest("GET", ref.path)
        return issue_journal.project_preview(project, issue["node_id"], fields)
    inputs: Json = {"project": project, "fields": dict(fields or {})}
    with issue_journal.write_request(
        ref, "add_to_project", inputs, steps, validate
    ) as state:
        issue_journal.write_project(ref, project, fields, (api, caller, _audit), state)
    return None
