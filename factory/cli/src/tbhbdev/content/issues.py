"""Scan and audit GitHub issue and project writes."""

import json
import os
import re
import subprocess  # nosec B404
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from html import unescape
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
                "project": _project_preview(project, "<created-issue-node-id>", fields),
            }
        return payload
    return issue_journal.create_issue(
        (api, repo, payload, caller),
        (project, fields),
        (IssueRef, _audit, ADD_ITEM, SET_FIELD),
    )


def add_comment(
    ref: IssueRef,
    text: str,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    api = client if client is not None else GhClient()
    repo = f"{ref.owner}/{ref.repo}"
    text = _outgoing_body(text)
    _check_text(api, text, "issue comment", _visibility(api, repo), repo=repo)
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
    name = issue_type.get("name") if isinstance(issue_type, dict) else None
    return name if isinstance(name, str) else None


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


def _field_variables(
    project: str, item: object, fields: ProjectFields | None
) -> list[Json]:
    return [
        {"project": project, "item": item, "field": field, "value": value}
        for field, value in (fields or {}).items()
    ]


def _project_preview(project: str, node: object, fields: ProjectFields | None) -> Json:
    variables = {"project": project, "content": node}
    return {
        "add_item": {"query": ADD_ITEM, "variables": variables},
        "set_fields": [
            {"query": SET_FIELD, "variables": value}
            for value in _field_variables(project, "<created-project-item-id>", fields)
        ],
    }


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
    if fields:
        _check_project_fields(api, project, fields)
    if dry_run:
        issue = api.rest("GET", ref.path)
        return _project_preview(project, issue["node_id"], fields)
    issue_journal.write_project(
        ref, project, fields, (api, caller, _audit, ADD_ITEM, SET_FIELD)
    )
    return None


ORG_FIELDS = """query($owner: String!) {
  organization(login: $owner) {
    issueFields(first: 50) {
      nodes { id name dataType audience options { id name } }
    }
  }
}"""
ISSUE_FIELD_VALUES = """query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    issue(number: $number) {
      issueFieldValues(first: 50) {
        nodes { field { id name } viewerCanRead value }
      }
    }
  }
}"""
SET_ORG_FIELDS = """mutation($issue: ID!, $fields: [IssueFieldCreateOrUpdateInput!]!) {
  setIssueFieldValue(input: {issueId: $issue, issueFields: $fields}) {
    issue { id }
  }
}"""
_VALUE_KEYS = {"TEXT": "textValue", "NUMBER": "numberValue", "DATE": "dateValue"}
_INCIDENT_WITHOUT = "Work type"


@dataclass(frozen=True)
class OrgFieldValue:
    """An organization field as one reader sees it.

    `readable` is false when the reader lacks access; `value` is then None
    too, so only `readable` tells that apart from an empty field.
    """

    value: str | float | None
    readable: bool = True


def _nodes(response: Json, *path: str) -> list[Json]:
    node: object = response.get("data")
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return cast("list[Json]", node) if isinstance(node, list) else []


def read_org_fields(
    ref: IssueRef, *, client: Client | None = None
) -> dict[str, OrgFieldValue]:
    """Read an issue's organization fields as native values by field name."""
    api = client if client is not None else GhClient()
    response = api.graphql(
        ISSUE_FIELD_VALUES,
        {"owner": ref.owner, "repo": ref.repo, "number": ref.number},
    )
    result: dict[str, OrgFieldValue] = {}
    for node in _nodes(response, "repository", "issue", "issueFieldValues", "nodes"):
        name = cast("Json", node["field"])["name"]
        if node.get("viewerCanRead") is True:
            result[cast("str", name)] = OrgFieldValue(
                cast("str | float | None", node["value"])
            )
        else:
            result[cast("str", name)] = OrgFieldValue(None, readable=False)
    return result


def _field_input(spec: Json, value: str | float) -> tuple[Json, str | None]:
    """Return the mutation input for one field and the option ID it selects."""
    name = spec["name"]
    if spec["dataType"] == "SINGLE_SELECT":
        options = cast("list[Json]", spec["options"])
        option = next((item for item in options if item["name"] == value), None)
        if option is None:
            message = f"{name} has no option {value!r}"
            raise Refused(message)
        option_id = cast("str", option["id"])
        return {"fieldId": spec["id"], "singleSelectOptionId": option_id}, option_id
    return {
        "fieldId": spec["id"],
        _VALUE_KEYS[cast("str", spec["dataType"])]: value,
    }, None


def _plan_org_fields(
    api: Client, ref: IssueRef, values: Mapping[str, str | float], *, create: bool
) -> tuple[Json, list[tuple[Json, Json, str | None]]]:
    declared = {
        cast("str", spec["name"]): spec
        for spec in _nodes(
            api.graphql(ORG_FIELDS, {"owner": ref.owner}),
            "organization",
            "issueFields",
            "nodes",
        )
    }
    issue = api.rest("GET", ref.path)
    incident = _issue_type(issue) == "Incident"
    if unknown := sorted(set(values) - set(declared)):
        message = f"unknown organization fields: {', '.join(unknown)}"
        raise Refused(message)
    if incident and _INCIDENT_WITHOUT in values:
        message = f"an Incident has no {_INCIDENT_WITHOUT} field"
        raise Refused(message)
    expected = set(declared) - ({_INCIDENT_WITHOUT} if incident else set())
    if create and (missing := sorted(expected - set(values))):
        message = f"missing organization fields: {', '.join(missing)}"
        raise Refused(message)
    repo = f"{ref.owner}/{ref.repo}"
    visibility = _visibility(api, repo)
    for name, value in values.items():
        if declared[name]["dataType"] == "TEXT":
            _check_text(api, str(value), "issue field", visibility, repo=repo)
    chosen = [
        (declared[name], *_field_input(declared[name], value))
        for name, value in values.items()
    ]
    return issue, chosen


def preview_org_fields(
    ref: IssueRef,
    values: Mapping[str, str | float],
    *,
    create: bool = False,
    client: Client | None = None,
) -> Json:
    """List each field ID, option ID, and audience; send no mutation."""
    api = client if client is not None else GhClient()
    _, chosen = _plan_org_fields(api, ref, values, create=create)
    return {
        "query": SET_ORG_FIELDS,
        "fields": [
            {
                "field": spec["name"],
                "field_id": spec["id"],
                "option_id": option_id,
                "audience": spec["audience"],
            }
            for spec, _, option_id in chosen
        ],
    }


def set_org_fields(
    ref: IssueRef,
    values: Mapping[str, str | float],
    *,
    create: bool = False,
    client: Client | None = None,
    caller: str = "tbhbdev",
) -> None:
    """Set organization fields by name, sending only the fields in `values`.

    Field and option IDs are discovered under the caller's identity. With
    `create`, every declared field must be supplied; an Incident has no Work
    type. Project membership is separate: see `add_to_project`.
    """
    api = client if client is not None else GhClient()
    issue, chosen = _plan_org_fields(api, ref, values, create=create)
    api.graphql(
        SET_ORG_FIELDS,
        {"issue": issue["node_id"], "fields": [sent for _, sent, _ in chosen]},
    )
    _audit(ref, "set_org_fields", "pass", caller=caller)
