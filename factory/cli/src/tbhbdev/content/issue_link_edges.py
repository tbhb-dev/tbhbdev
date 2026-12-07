"""Write issue links and describe each successful change in both directions."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast

from tbhbdev.content import issue_journal, issues
from tbhbdev.content.issue_client import IssueRef, audit, visibility
from tbhbdev.content_model import Json, Refused, render_issue_body, split_issue_record

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tbhbdev.content.issue_client import Client

type EdgeKind = Literal["parent", "blocked-by", "duplicate-of", "prerequisite"]

_REVERSE = {
    "parent": "sub-issue",
    "blocked-by": "blocking",
    "duplicate-of": "duplicated-by",
    "prerequisite": "prerequisite-for",
}


@dataclass(frozen=True)
class Edge:
    source: IssueRef
    kind: str
    target: IssueRef


@dataclass(frozen=True)
class EdgeChange:
    forward: Edge
    reverse: Edge
    preview: Json | None
    satisfied: bool | None


@dataclass(frozen=True)
class WriteOptions:
    client: Client | None = None
    caller: str = "tbhbdev"
    dry_run: bool = False


def _record_update(values: Json, target: str, kind: str, *, remove: bool) -> Json:
    changed = values.copy()
    if kind == "duplicate-of":
        if not remove:
            changed[kind] = target
        elif changed.get(kind) == target:
            del changed[kind]
    else:
        key = "prerequisites"
        existing = cast("list[str]", values.get(key, []))
        if remove:
            remaining = [pr for pr in existing if pr != target]
            if remaining:
                changed[key] = remaining
            else:
                changed.pop(key, None)
        elif target not in existing:
            changed[key] = [*existing, target]
    return changed


def _write_record_edge(
    edge: Edge, options: WriteOptions, *, remove: bool
) -> tuple[Json | None, bool | None]:
    source, kind, target = edge.source, edge.kind, edge.target
    operation = f"{'remove' if remove else 'set'}_{kind.replace('-', '_')}"
    repo = f"{source.owner}/{source.repo}"
    api = issues.resolve_client(options.client, repo)
    original = ""
    payload: Json = {}
    satisfied = None
    if not remove and kind == "prerequisite":
        pr = api.rest(
            "GET", f"/repos/{target.owner}/{target.repo}/pulls/{target.number}"
        )
        satisfied = pr["merged"] is True

    def validate(_pending: Sequence[str]) -> None:
        nonlocal original
        current = api.rest("GET", source.path)
        if "pull_request" in current:
            message = f"{source.issue_id} is a pull request"
            raise Refused(message)
        if kind == "duplicate-of" and not remove:
            if source.issue_id.casefold() == target.issue_id.casefold():
                message = f"{source.issue_id} cannot be a duplicate of itself"
                raise Refused(message)
            if "pull_request" in api.rest("GET", target.path):
                message = f"{target.issue_id} is a pull request"
                raise Refused(message)
        original = cast("str", current.get("body") or "")
        prose, record = split_issue_record(original)
        values = record or {}
        updated = _record_update(values, target.issue_id, kind, remove=remove)
        if updated != values:
            body = render_issue_body(prose, updated)
            issues.check_text(api, body, "issue body", visibility(api, repo), repo=repo)
            payload["body"] = body

    if options.dry_run:
        validate((operation,))
        return payload, satisfied
    with issue_journal.write_request(
        (source, target),
        operation,
        {"endpoint": target.issue_id},
        (operation,),
        validate,
    ) as state:
        journal, receipt = state or (None, None)
        if receipt is not None and not receipt.pending_steps:
            return None, satisfied
        if payload:
            latest = api.rest("GET", source.path)
            if (latest.get("body") or "") != original:
                message = f"{source.issue_id} changed before the link could be written"
                raise issue_journal.JournalConflict(message)
            api.rest("PATCH", source.path, payload)
            audit(source, operation, "pass", caller=options.caller)
        if journal is not None and receipt is not None:
            journal.advance(receipt, operation, source.issue_id)
    return None, satisfied


def write_edge(
    source: IssueRef,
    target: IssueRef,
    kind: EdgeKind,
    *,
    remove: bool = False,
    options: WriteOptions = WriteOptions(),
) -> EdgeChange:
    """Set or remove a link from an issue to its target.

    Parent links point from child to parent. A prerequisite points to a pull
    request and reports whether GitHub says it is merged. Duplicate targets
    and prerequisites are stored in the issue record.
    """
    forward = Edge(source, kind, target)
    reverse = Edge(target, _REVERSE[kind], source)
    satisfied = None
    if kind == "parent":
        write = issues.unlink_sub_issue if remove else issues.link_sub_issue
        preview = write(
            target,
            source,
            client=options.client,
            caller=options.caller,
            dry_run=options.dry_run,
        )
    elif kind == "blocked-by":
        write = issues.unlink_dependency if remove else issues.link_dependency
        preview = write(
            source,
            target,
            client=options.client,
            caller=options.caller,
            dry_run=options.dry_run,
        )
    else:
        preview, satisfied = _write_record_edge(forward, options, remove=remove)
    return EdgeChange(forward, reverse, preview, satisfied)


def write_relationship_preview(
    first: IssueRef,
    second: IssueRef,
    *,
    action: tuple[EdgeKind, bool],
    caller: str,
    dry_run: bool,
) -> Json | None:
    """Preserve the command's parent-first arguments and preview payload."""
    kind, remove = action
    source, target = (second, first) if kind == "parent" else (first, second)
    return write_edge(
        source,
        target,
        kind,
        remove=remove,
        options=WriteOptions(caller=caller, dry_run=dry_run),
    ).preview
