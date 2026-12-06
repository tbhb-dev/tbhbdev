"""Scan and audit GitHub issue and project writes."""

import hashlib
import json
import re
import subprocess  # nosec B404
from contextlib import suppress
from html import unescape
from typing import TYPE_CHECKING, cast
from urllib.parse import unquote

from tbhbdev.content import issue_journal, issue_relationships
from tbhbdev.content.issue_client import Client, GhClient, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content_model import Json, Refused, normalize
from tbhbdev.content_vet import check_close, format_refusal
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request.tools import find_tool, root

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

type ProjectFields = Mapping[str, Json]

__all__ = [
    "ADD_ITEM",
    "SET_FIELD",
    "Client",
    "GhClient",
    "IssueRef",
    "Json",
    "ProjectFields",
    "Refused",
    "add_comment",
    "add_to_project",
    "close_issue",
    "create_issue",
    "link_dependency",
    "link_sub_issue",
    "unlink_dependency",
    "unlink_sub_issue",
]

ADD_ITEM = issue_journal.ADD_ITEM
SET_FIELD = issue_journal.SET_FIELD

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
_ISSUE_PAGES = """query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    nameWithOwner
    issues(first: 100, after: $cursor, states: [OPEN, CLOSED],
           orderBy: {field: CREATED_AT, direction: ASC}) {
      nodes { node_id: id number body }
      pageInfo { hasNextPage endCursor }
    }
  }
}"""


def _client(
    client: Client | None, repository: str, *, projects: bool = False
) -> Client:
    if client is not None:
        return client
    api = GhClient()
    if isinstance(GhClient, type) and isinstance(api, GhClient):
        api.configure(repository, projects=projects)
    return api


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
    api = _client(client, repo, projects=project is not None)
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
    request = (api, repo, payload, caller)
    destination = (project, fields)
    active = issue_journal.current_request.get()
    if active is None:
        return issue_journal.create_issue(request, destination, (IssueRef, _audit))
    return _create_with_receipt(active, request, destination)


def _marked_issue(node: object, marker: str) -> tuple[int, str] | None:
    if isinstance(node, dict):
        if "pull_request" in node:
            return None
        number, node_id, body = (
            node.get("number"),
            node.get("node_id"),
            node.get("body"),
        )
        if (
            type(number) is int
            and number > 0
            and isinstance(node_id, str)
            and node_id
            and isinstance(body, str)
        ):
            return (number, node_id) if marker in body.splitlines() else None
    message = "issue create recovery received an incomplete issue"
    raise Refused(message)


def _recover_created_issue(api: Client, repo: str, marker: str) -> IssueRef | None:
    owner, name = repo.split("/")
    cursor: str | None = None
    cursors: set[str] = set()
    candidate: tuple[int, str] | None = None
    incomplete = "issue create recovery could not read all issues"
    while True:
        try:
            response = api.graphql(
                _ISSUE_PAGES, {"owner": owner, "name": name, "cursor": cursor}
            )
        except OSError, RuntimeError, ValueError, subprocess.SubprocessError:
            raise Refused(incomplete) from None
        data = response.get("data")
        repository = data.get("repository") if isinstance(data, dict) else None
        if (
            response.get("errors")
            or not isinstance(repository, dict)
            or repository.get("nameWithOwner") != repo
            or not isinstance(issues := repository.get("issues"), dict)
        ):
            raise Refused(incomplete)
        nodes, info = issues.get("nodes"), issues.get("pageInfo")
        if not isinstance(nodes, list) or not isinstance(info, dict):
            raise Refused(incomplete)
        for node in cast("list[object]", nodes):
            if found := _marked_issue(node, marker):
                if candidate is not None:
                    message = "issue create recovery found duplicate markers"
                    raise issue_journal.JournalConflict(message)
                candidate = found
        if info.get("hasNextPage") is False:
            break
        end = info.get("endCursor")
        if (
            info.get("hasNextPage") is not True
            or not isinstance(end, str)
            or not end
            or end in cursors
        ):
            raise Refused(incomplete)
        cursors.add(end)
        cursor = end
    if candidate is None:
        return None
    ref = IssueRef(owner, name, candidate[0])
    try:
        verified = api.rest("GET", ref.path)
    except OSError, RuntimeError, ValueError, subprocess.SubprocessError:
        message = "issue create recovery could not read the matched issue"
        raise Refused(message) from None
    if _marked_issue(verified, marker) != candidate:
        message = "issue create recovery found a conflicting issue"
        raise issue_journal.JournalConflict(message)
    return ref


def _create_with_receipt(
    active: issue_journal._ActiveRequest,
    request: tuple[Client, str, Json, str],
    destination: tuple[str | None, ProjectFields | None],
) -> IssueRef:
    api, repo, payload, caller = request
    project, fields = destination
    step = "create_issue"
    steps = [
        step,
        *(issue_journal.project_steps(fields) if project is not None else []),
    ]
    inputs = {
        "repo": repo,
        "payload": payload,
        "project": project,
        "fields": dict(fields or {}),
        "origin": active.origin,
    }
    canonical = json.dumps({"op": step, "payload": inputs}, sort_keys=True)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    journal = active.journal
    owner, name = repo.split("/")
    with journal.lock_ids([f"request:{active.request_id}"]):
        existing = journal.receipt(active.request_id)
        receipt = journal.reserve(digest, steps)
        if receipt.issue_id is None:
            marker = f"<!-- tbhbdev-issue:{receipt.opaque_marker} -->"
            ref = _recover_created_issue(api, repo, marker) if existing else None
            if ref is None:
                proof = journal.root / f"rejected-{receipt.opaque_marker}"
                if existing is not None:
                    try:
                        proof.unlink()
                    except FileNotFoundError:
                        message = "issue create outcome is uncertain; keep the request"
                        raise Refused(message) from None
                try:
                    result = api.rest(
                        "POST",
                        f"/repos/{repo}/issues",
                        {**payload, "body": f"{payload['body']}\n\n{marker}"},
                    )
                except subprocess.CalledProcessError as exc:
                    # Only a definitive rejection is proof that the POST did not create.
                    if exc.stderr == "gh: Validation Failed (HTTP 422)\n":
                        proof.touch(mode=0o600)
                    raise
                number = result.get("number")
                if type(number) is not int or number <= 0 or "pull_request" in result:
                    message = "issue create outcome is uncertain; invalid GitHub reply"
                    raise Refused(message)
                ref = IssueRef(owner, name, number)
            receipt = journal.advance(receipt, step, ref.issue_id)
            if journal.receipt(active.request_id) != receipt:
                message = (
                    "issue create recovery could not confirm the reserved issue ID"
                )
                raise issue_journal.JournalConflict(message)
            _audit(ref, step, "pass", caller=caller)
        else:
            bound_repo, _, number = receipt.issue_id.partition("#")
            if step not in receipt.completed_steps or bound_repo != repo:
                message = "issue create recovery found a conflicting reserved issue ID"
                raise issue_journal.JournalConflict(message)
            ref = IssueRef(owner, name, int(number))
        if project is not None and receipt.pending_steps:
            issue_journal.write_project(
                ref, project, fields, (api, caller, _audit), (journal, receipt)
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
    api = _client(client, f"{ref.owner}/{ref.repo}")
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
    api = _client(client, f"{ref.owner}/{ref.repo}")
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
        (ref,), "write_text", writes, tuple(writes), validate
    ) as state:
        issue_journal.apply_text_writes(ref, writes, (*context, _audit), state)
    return None


def link_sub_issue(
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client | None = None,
    # Mutmut's wrapper binds this default before calling a mutant.
    caller: str = "tbhbdev",  # pragma: no mutate
    dry_run: bool = False,
) -> Json | None:
    """Delegate sub-issue linking to issue_relationships using issues.GhClient."""
    api = _client(client, f"{parent.owner}/{parent.repo}")
    return issue_relationships.link_sub_issue(
        parent, child, client=api, caller=caller, dry_run=dry_run
    )


def unlink_sub_issue(
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Delegate sub-issue unlinking to issue_relationships using issues.GhClient."""
    api = _client(client, f"{parent.owner}/{parent.repo}")
    return issue_relationships.unlink_sub_issue(
        parent, child, client=api, caller=caller, dry_run=dry_run
    )


def link_dependency(
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Delegate dependency linking to issue_relationships using issues.GhClient."""
    api = _client(client, f"{blocked.owner}/{blocked.repo}")
    return issue_relationships.link_dependency(
        blocked, blocker, client=api, caller=caller, dry_run=dry_run
    )


def unlink_dependency(
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Delegate dependency unlinking to issue_relationships using issues.GhClient."""
    api = _client(client, f"{blocked.owner}/{blocked.repo}")
    return issue_relationships.unlink_dependency(
        blocked, blocker, client=api, caller=caller, dry_run=dry_run
    )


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
    api = _client(client, f"{ref.owner}/{ref.repo}", projects=True)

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
        (ref,), "add_to_project", inputs, steps, validate
    ) as state:
        issue_journal.write_project(ref, project, fields, (api, caller, _audit), state)
    return None
