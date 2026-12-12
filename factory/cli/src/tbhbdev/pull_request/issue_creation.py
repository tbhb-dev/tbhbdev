"""Create and verify typed GitHub issues from the CLI."""

import argparse
import json
import os
import subprocess  # nosec B404
import sys
from typing import cast
from uuid import UUID, uuid7

from tbhbdev import issue_check
from tbhbdev.content import issues as content
from tbhbdev.content import org_fields, task_parent
from tbhbdev.content.issue_client import GitHubClient, IssueRef, visibility
from tbhbdev.content.issues import _outgoing_body, issue_create, issue_journal
from tbhbdev.pull_request import close
lazy from tbhbdev.support.json import Json

_PUBLIC_REPO = "tbhb-dev/tbhbdev"
# Every status `--status` takes sits in the Work project's Backlog column.
_STATUSES = ("Draft", "Needs info", "Parked")
_BACKLOG = "Backlog"
_WORK_QUERY = (
    "query($owner: String!) { organization(login: $owner) { projectsV2(first: 20, "
    'query: "Work") { nodes { id title fields(first: 50) { nodes { ... on '
    "ProjectV2SingleSelectField { id name options { id name } } } } } } } }"
)
_WORK_STATUS_QUERY = (
    "query($issue: ID!) { node(id: $issue) { ... on Issue { projectItems(first: 20) "
    '{ nodes { project { id } fieldValueByName(name: "Status") { ... on '
    "ProjectV2ItemFieldSingleSelectValue { name } } } } } } }"
)


def _verify_created_issue(current: Json, payload: Json, marker: str) -> None:
    labels = current.get("labels")
    names = (
        [
            label.get("name") if isinstance(label, dict) else None
            for label in cast("list[object]", labels)
        ]
        if isinstance(labels, list)
        else None
    )
    body = current.get("body")
    checks = {
        "title": current.get("title") == payload["title"],
        "type": issue_check.issue_type_name(current) == payload["type"],
        "labels": names is not None
        and all(isinstance(name, str) for name in names)
        and set(names) == set(cast("list[str]", payload["labels"])),
        "UUID": isinstance(body, str) and marker in body.splitlines(),
    }
    if mismatch := ", ".join(field for field, matches in checks.items() if not matches):
        msg = f"GitHub issue verification failed for {mismatch}"
        raise content.Refused(msg)


def _work_target(api: GitHubClient) -> tuple[str, dict[str, Json]]:
    """Find the Work project and the field write that files a new item in Backlog."""
    owner = _PUBLIC_REPO.partition("/")[0]
    data = cast("Json", api.graphql(_WORK_QUERY, {"owner": owner})["data"])
    found = cast("Json", cast("Json", data["organization"])["projectsV2"])
    project = next(
        (n for n in cast("list[Json]", found["nodes"]) if n["title"] == "Work"), None
    )
    if project is None:
        msg = f"{owner} has no Work project"
        raise content.Refused(msg)
    for field in cast("list[Json]", cast("Json", project["fields"])["nodes"]):
        if field.get("name") == "Status":
            for option in cast("list[Json]", field.get("options") or []):
                if option["name"] == _BACKLOG:
                    value: Json = {"singleSelectOptionId": option["id"]}
                    return cast("str", project["id"]), {cast("str", field["id"]): value}
    msg = f"the Work project has no Status option {_BACKLOG}"
    raise content.Refused(msg)


def _verify_work(
    api: GitHubClient, ref: IssueRef, current: Json, expected: tuple[str, str, str]
) -> None:
    """Refuse unless the stored ID and Status equal what create wrote."""
    project, request_id, status = expected
    stored = org_fields.read_org_fields(ref, client=api).get("ID")
    response = api.graphql(_WORK_STATUS_QUERY, {"issue": current["node_id"]})
    node = cast("Json", cast("Json", response["data"])["node"])
    items = cast("list[Json]", cast("Json", node["projectItems"])["nodes"])
    work_status = next(
        (
            cast("Json", item.get("fieldValueByName") or {}).get("name")
            for item in items
            if cast("Json", item["project"])["id"] == project
        ),
        None,
    )
    mismatch = [
        name
        for name, matches in (
            ("ID", stored is not None and stored.value == request_id),
            (
                "Status",
                isinstance(work_status, str)
                and org_fields.read_vault_status(ref, work_status, client=api)
                == status,
            ),
        )
        if not matches
    ]
    if mismatch:
        msg = f"GitHub issue read-back failed for {', '.join(mismatch)}"
        raise content.Refused(msg)


def _field_values(
    api: GitHubClient, named: list[tuple[str, str]], request_id: str, visibility: str
) -> dict[str, str]:
    """Return the organization fields to set; the ID always comes from the request."""
    values = {**dict(named), "ID": request_id}
    for text in values.values():
        content.check_text(api, text, "issue field", visibility, repo=_PUBLIC_REPO)
    return values


def _print_plan(args: argparse.Namespace, receipt: Json, plan: Json) -> None:
    if args.json:
        receipt["preview"] = plan
    else:
        print(json.dumps(plan))


def _finish(receipt: Json, step: str) -> None:
    cast("list[str]", receipt["pending_steps"]).remove(step)
    cast("list[str]", receipt["completed_steps"]).append(step)


def _create_on_github(args: argparse.Namespace, receipt: Json) -> None:
    caller = "tbhbdev issue create"
    if args.reason is not None:
        caller += f": {args.reason}"
    body = args.body_file.read_text(encoding="utf-8")
    close.validate_issue(args, body)
    marker = f"<!-- tbhbdev-issue-id:{receipt['request_id']} -->"
    body = _outgoing_body(body).rstrip("\r\n")
    body = f"{body}\n\n{marker}"
    payload: Json = {
        "title": args.title,
        "body": body,
        "type": args.type,
        "labels": args.label,
    }
    api = GitHubClient()
    visibility_name = visibility(api, _PUBLIC_REPO)
    for text, what in (
        (args.title, "issue title"),
        (body, "issue body"),
        (args.type, "issue type"),
        *((label, "issue label") for label in args.label),
    ):
        content.check_text(api, text, what, visibility_name, repo=_PUBLIC_REPO)
    parent = close.issue_ref(args.parent, _PUBLIC_REPO) if args.parent else None
    if parent is not None and args.type == "Task":
        task_parent.check_task_parent(parent, client=api)
    request_id = cast("str", receipt["request_id"])
    status = args.status or "Draft"
    values = _field_values(api, args.field, request_id, visibility_name)
    api.configure(_PUBLIC_REPO, projects=True)
    project, work_fields = _work_target(api)
    if args.dry_run:
        plan: Json = {
            **payload,
            "org_fields": values,
            "status": status,
            "work": issue_journal.project_preview(
                project, "<created-issue-node-id>", work_fields
            ),
        }
        _print_plan(args, receipt, plan)
        return

    journal = issue_journal.IssueJournal()
    with journal.request(request_id):
        ref = issue_create.create_issue(
            (api, _PUBLIC_REPO, payload, caller), (project, work_fields)
        )
    receipt["issue_id"] = ref.issue_id
    _finish(receipt, "create_issue")
    _finish(receipt, "add_to_work")
    current = api.rest("GET", ref.path)
    _verify_created_issue(current, payload, marker)
    _finish(receipt, "verify_issue")
    if not args.json:
        print(f"https://github.com/{ref.owner}/{ref.repo}/issues/{ref.number}")
        print(ref.number, flush=True)
    org_fields.set_org_fields(ref, values, client=api, caller=caller)
    org_fields.write_vault_status(ref, status, org_fields, client=api)
    _finish(receipt, "set_fields")
    _verify_work(api, ref, current, (project, request_id, status))
    _finish(receipt, "read_back")
    if parent is not None:
        with journal.request(f"{request_id}:parent"):
            content.link_sub_issue(parent, ref, client=api, caller=caller)
        _finish(receipt, "link_parent")
    if args.blocked_by is not None:
        blocker = close.issue_ref(args.blocked_by, _PUBLIC_REPO)
        with journal.request(f"{request_id}:blocker"):
            content.link_dependency(ref, blocker, client=api, caller=caller)
        _finish(receipt, "link_blocker")


def _field(raw: str) -> tuple[str, str]:
    name, sep, text = raw.partition("=")
    if not sep or not name.strip():
        msg = f"expected NAME=VALUE, got {raw!r}"
        raise argparse.ArgumentTypeError(msg)
    return name, text


def main(argv: list[str], prog: str) -> int:
    parser = argparse.ArgumentParser(prog=f"{prog} create")
    close.add_creation_arguments(parser)
    parser.add_argument(
        "--request-id", type=UUID, help="UUID to reserve before writing."
    )
    parser.add_argument("--json", action="store_true", help="Print the issue receipt.")
    parser.add_argument(
        "--status", choices=_STATUSES, help="Work status to file under (Draft)."
    )
    parser.add_argument(
        "--field",
        action="append",
        type=_field,
        default=[],
        metavar="NAME=VALUE",
        help="Organization field to set; repeat for more.",
    )
    args = parser.parse_args(argv)
    if args.repo.casefold() != _PUBLIC_REPO:
        if args.request_id is not None or args.json or args.status or args.field:
            parser.error(
                f"--request-id, --json, --status and --field require --repo "
                f"{_PUBLIC_REPO}"
            )
        close.trailer(os.environ)
        return close.write_issue(args)

    args.repo = _PUBLIC_REPO
    request_id = args.request_id or uuid7()
    if request_id.version not in (4, 7):
        parser.error("--request-id must be a UUID v4 or v7")
    pending = [
        "create_issue",
        "add_to_work",
        "verify_issue",
        "set_fields",
        "read_back",
    ]
    if args.parent is not None:
        pending.append("link_parent")
    if args.blocked_by is not None:
        pending.append("link_blocker")
    receipt: Json = {
        "request_id": str(request_id),
        "id": str(request_id),
        "issue_id": None,
        "completed_steps": [],
        "pending_steps": pending,
    }
    try:
        if os.environ.get("TBHBDEV_ISSUE_WRITER") != "github":
            msg = (
                f"{_PUBLIC_REPO} uses the local vault as its issue tracker; "
                "create a local issue file instead of a GitHub issue"
            )
            raise content.Refused(msg)
        if args.type in {"Incident", "Problem", "Request", "Decision"}:
            msg = f"{args.type} issues use a separate app"
            raise content.Refused(msg)
        _create_on_github(args, receipt)
    except subprocess.CalledProcessError as exc:
        print(exc.stderr, end="", file=sys.stderr)
        return exc.returncode
    except (
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
        subprocess.SubprocessError,
    ) as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        if args.json:
            receipt["status"] = "pending" if pending else "completed"
            print(json.dumps(receipt))
    return 0
