"""Create GitHub issues and recover journaled writes after interrupted requests."""

from typing import TYPE_CHECKING, cast

from tbhbdev.content import issue_journal
from tbhbdev.content.issue_client import (
    REQUESTS_APP,
    CalledProcessError,
    IssueRef,
    SubprocessError,
    audit,
)
from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from tbhbdev.content.issue_client import Client
    from tbhbdev.content_model import Json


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


def _issue_page(api: Client, repo: str, variables: Json) -> tuple[list[object], Json]:
    incomplete = "issue create recovery could not read all issues"
    try:
        response = api.graphql(_ISSUE_PAGES, variables)
    except OSError, RuntimeError, ValueError, SubprocessError:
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
    return nodes, info


def _find_marked_issue(api: Client, repo: str, marker: str) -> tuple[int, str] | None:
    owner, name = repo.split("/")
    cursor: str | None = None
    cursors: set[str] = set()
    candidate: tuple[int, str] | None = None
    while True:
        nodes, info = _issue_page(
            api, repo, {"owner": owner, "name": name, "cursor": cursor}
        )
        for node in nodes:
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
            message = "issue create recovery could not read all issues"
            raise Refused(message)
        cursors.add(end)
        cursor = end
    return candidate


def _recover_created_issue(api: Client, repo: str, marker: str) -> IssueRef | None:
    if (candidate := _find_marked_issue(api, repo, marker)) is None:
        return None
    owner, name = repo.split("/")
    ref = IssueRef(owner, name, candidate[0])
    try:
        verified = api.rest("GET", ref.path)
    except OSError, RuntimeError, ValueError, SubprocessError:
        message = "issue create recovery could not read the matched issue"
        raise Refused(message) from None
    if _marked_issue(verified, marker) != candidate:
        message = "issue create recovery found a conflicting issue"
        raise issue_journal.JournalConflict(message)
    return ref


def _resolve_create(
    request: tuple[Client, str, Json, str],
    receipt: issue_journal.IssueReceipt,
    root: Path,
    *,
    resume: bool,
) -> int:
    api, repo, payload, _ = request
    marker = f"<!-- tbhbdev-issue:{receipt.opaque_marker} -->"
    proof = root / f"rejected-{receipt.opaque_marker}"
    if resume:
        if ref := _recover_created_issue(api, repo, marker):
            return ref.number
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
    except CalledProcessError as exc:
        # Only a definitive rejection is proof that the POST did not create.
        if exc.stderr == "gh: Validation Failed (HTTP 422)\n":
            proof.touch(mode=0o600)
        raise
    number = result.get("number")
    if type(number) is not int or number <= 0 or "pull_request" in result:
        message = "issue create outcome is uncertain; invalid GitHub reply"
        raise Refused(message)
    return number


def _create_with_receipt(
    journal: issue_journal.IssueJournal,
    active: tuple[str, str | None],
    request: tuple[Client, str, Json, str],
    destination: tuple[str | None, Mapping[str, Json] | None],
) -> IssueRef:
    api, repo, payload, caller = request
    project, fields = destination
    request_id, origin = active
    step = "create_issue"
    steps = [
        step,
        *(issue_journal.project_steps(fields) if project is not None else []),
    ]
    inputs: Json = {
        "repo": repo,
        "payload": payload,
        "project": project,
        "fields": dict(fields or {}),
        "origin": origin,
    }
    digest = issue_journal.request_digest(step, inputs)
    owner, name = repo.split("/")
    with journal.lock_ids([f"request:{request_id}"]):
        existing = journal.receipt(request_id)
        receipt = journal.reserve(digest, steps)
        if receipt.issue_id is None:
            number = _resolve_create(
                request, receipt, journal.root, resume=existing is not None
            )
            ref = IssueRef(owner, name, number)
            receipt = journal.advance(receipt, step, ref.issue_id)
            if journal.receipt(request_id) != receipt:
                message = (
                    "issue create recovery could not confirm the reserved issue ID"
                )
                raise issue_journal.JournalConflict(message)
            app = getattr(api, "app", None)
            audit(
                ref,
                step,
                "pass",
                caller=caller,
                app=app if app == REQUESTS_APP else None,
            )
        else:
            bound_repo, _, number = receipt.issue_id.partition("#")
            if step not in receipt.completed_steps or bound_repo != repo:
                message = "issue create recovery found a conflicting reserved issue ID"
                raise issue_journal.JournalConflict(message)
            ref = IssueRef(owner, name, int(number))
        if project is not None and receipt.pending_steps:
            issue_journal.write_project(
                ref, project, fields, (api, caller, audit), (journal, receipt)
            )
        return ref


def create_issue(
    request: tuple[Client, str, Json, str],
    destination: tuple[str | None, Mapping[str, Json] | None],
) -> IssueRef:
    """Create an issue and resume an active receipt if one exists."""
    active = issue_journal.current_request.get()
    if active is not None:
        return _create_with_receipt(
            active.journal, (active.request_id, active.origin), request, destination
        )

    api, repo, payload, caller = request
    project, fields = destination
    owner, name = repo.split("/")
    result = api.rest("POST", f"/repos/{repo}/issues", payload)
    ref = IssueRef(owner, name, cast("int", result["number"]))
    app = getattr(api, "app", None)
    audit(
        ref,
        "create_issue",
        "pass",
        caller=caller,
        app=app if app == REQUESTS_APP else None,
    )
    if project is not None:
        issue_journal.write_project(ref, project, fields, (api, caller, audit))
    return ref
