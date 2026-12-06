"""Scan and audit GitHub issue and project writes."""

import re
import subprocess  # nosec B404
from contextlib import suppress
from html import unescape
from typing import TYPE_CHECKING, NoReturn, cast
from urllib.parse import unquote

from tbhbdev.content import (
    issue_create,
    issue_journal,
    issue_projects,
    issue_relationships,
    issue_work_notes,
)
from tbhbdev.content.issue_client import Client, GhClient, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.issue_projects import ProjectFields
from tbhbdev.content.issue_work_notes import WORK_NOTE_KINDS, WorkNote
from tbhbdev.content_model import Json, Refused, normalize
from tbhbdev.content_vet import check, check_close, format_refusal
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request.tools import find_tool, root

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "ADD_ITEM",
    "SET_FIELD",
    "WORK_NOTE_KINDS",
    "Client",
    "GhClient",
    "IssueRef",
    "Json",
    "ProjectFields",
    "Refused",
    "WorkNote",
    "add_comment",
    "add_to_project",
    "close_issue",
    "create_issue",
    "link_dependency",
    "link_issue",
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
        issue_projects.check_project_fields(
            api, project, fields, check_text=_check_text
        )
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
    return issue_create.create_issue((api, repo, payload, caller), (project, fields))


def add_comment(
    ref: IssueRef,
    text: str | WorkNote,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Scan and audit an issue comment, with a durable ID for a work note."""
    repo = f"{ref.owner}/{ref.repo}"
    api = _client(client, repo)
    if isinstance(text, str):
        return _write_text(ref, (api, caller), text, None, dry_run=dry_run)
    return issue_work_notes.add_work_note(
        ref, text, (api, caller), (_check_text, check), dry_run=dry_run
    )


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
        message = "\n".join(map(format_refusal, refusals))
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
    return issue_projects.add_to_project(
        ref, project, fields, (api, caller, _check_text), dry_run=dry_run
    )


check_text = _check_text
resolve_client = _client

_MAX_CHILDREN = 100
_MAX_DEPTH = 8
_REQ_PARENT = {"Epic": "Initiative", "Feature": "Epic"}
_EDGES = {
    "parent": ("parent", "parent", "sub_issue"),
    "blocked-by": ("dependency", "blocked_by", "blocking"),
    "blocking": ("dependency", "blocked_by", "blocking"),
    "duplicate-of": ("duplicate", "duplicate_of", "duplicated_by"),
    "related": ("related", "related_to", "related_to"),
    "pr": ("pr_prerequisite", "pr_prerequisite", "prerequisite_for"),
}
_AUDIT = {
    "duplicate-of": ("link_duplicate", "unlink_duplicate"),
    "related": ("link_related", "unlink_related"),
    "pr": ("link_pr_prerequisite", "unlink_pr_prerequisite"),
}


def _refuse(msg: str) -> NoReturn:
    raise Refused(msg)


def _read_endpoint(
    api: Client, ref: IssueRef, *, is_pr: bool = False, version: object = None
) -> Json:
    path = f"/repos/{ref.owner}/{ref.repo}/pulls/{ref.number}" if is_pr else ref.path
    try:
        data = api.rest("GET", path)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        msg = f"cannot read endpoint {ref.issue_id}"
        raise Refused(msg) from exc
    if not isinstance(data, dict) or type(data.get("id")) is not int:
        _refuse(f"cannot read numeric ID for {ref.issue_id}")
    if version is not None and data.get("version") != version:
        _refuse(f"version mismatch for {ref.issue_id}: expected {version}")
    return data


def _check_parent(
    parent: IssueRef, child: IssueRef, p_data: Json, c_data: Json
) -> None:
    if c_data.get("parent") or c_data.get("parent_issue_url"):
        _refuse(f"{child.issue_id} already has a parent")
    ct = c_type.get("name") if isinstance(c_type := c_data.get("type"), dict) else None
    pt = p_type.get("name") if isinstance(p_type := p_data.get("type"), dict) else None
    if ct == "Initiative":
        _refuse(f"Cannot link {child.issue_id}: Initiative cannot have a parent")
    if (
        isinstance(ct, str)
        and ct in _REQ_PARENT
        and isinstance(pt, str)
        and pt != _REQ_PARENT[ct]
    ):
        req = _REQ_PARENT[ct]
        _refuse(f"Cannot link {child.issue_id}: {ct} requires an {req} parent")
    summary = p_data.get("sub_issues_summary")
    total = (
        summary.get("total") if isinstance(summary, dict) else p_data.get("child_count")
    )
    if type(total) is int and total >= _MAX_CHILDREN:
        _refuse(f"{parent.issue_id} reached child limit {_MAX_CHILDREN}")
    seen: set[object] = {c_data["id"], p_data["id"]}
    depth, cur = 1, cast("object", p_data)
    while isinstance(cur, dict) and isinstance(anc := cur.get("parent"), dict):
        aid = anc.get("id")
        if aid == c_data["id"] or (isinstance(aid, int) and aid in seen):
            _refuse(f"parent cycle detected involving {child.issue_id}")
        if isinstance(aid, int):
            seen.add(aid)
        depth += 1
        if depth > _MAX_DEPTH:
            _refuse(f"parent hierarchy exceeds maximum depth {_MAX_DEPTH}")
        cur = anc


def _check_dep_cycle(
    api: Client, blocked_id: object, blocker: IssueRef, b_data: Json
) -> None:
    queue, seen = [b_data], {b_data["id"]}
    while queue:
        cur = queue.pop(0)
        raw = cur.get("blocked_by")
        if not isinstance(raw, list) and cur is b_data:
            with suppress(
                OSError, RuntimeError, ValueError, subprocess.CalledProcessError
            ):
                fetched = api.rest("GET", f"{blocker.path}/dependencies/blocked_by")
                raw = fetched if isinstance(fetched, list) else None
        for item in cast("list[object]", raw) if isinstance(raw, list) else ():
            if isinstance(item, dict):
                if item.get("id") == blocked_id:
                    _refuse(f"dependency cycle detected involving {blocker.issue_id}")
                if isinstance(iid := item.get("id"), int) and iid not in seen:
                    seen.add(iid)
                    queue.append(item)


def _apply_link(
    api: Client,
    refs: tuple[IssueRef, IssueRef],
    data: tuple[Json, Json],
    relation: str,
    opts: tuple[bool, str, bool],
) -> None:
    source, target = refs
    s_data, t_data = data
    remove, caller, dry_run = opts
    if relation == "parent":
        if not remove:
            _check_parent(target, source, t_data, s_data)
            link_sub_issue(target, source, client=api, caller=caller, dry_run=dry_run)
        else:
            unlink_sub_issue(target, source, client=api, caller=caller, dry_run=dry_run)
    elif relation in {"blocked-by", "blocking"}:
        blocked, blocker = (
            (source, target) if relation == "blocked-by" else (target, source)
        )
        if not remove:
            b_id = (s_data if relation == "blocked-by" else t_data)["id"]
            _check_dep_cycle(
                api, b_id, blocker, t_data if relation == "blocked-by" else s_data
            )
            link_dependency(
                blocked, blocker, client=api, caller=caller, dry_run=dry_run
            )
        else:
            unlink_dependency(
                blocked, blocker, client=api, caller=caller, dry_run=dry_run
            )
    elif not dry_run:
        if relation == "duplicate-of":
            body: Json = (
                {"state": "open"}
                if remove
                else {"state": "closed", "state_reason": "duplicate"}
            )
            api.rest("PATCH", source.path, body)
        _audit(source, _AUDIT[relation][int(remove)], caller=caller)


def link_issue(
    source: IssueRef,
    target: IssueRef,
    relation: str,
    *,
    client: Client | None = None,
    **opts: object,
) -> Json:
    """Validate and apply or remove an issue relationship or PR prerequisite."""
    if relation not in _EDGES:
        _refuse(f"unsupported link relation: {relation}")
    if relation != "pr" and source == target:
        _refuse(f"cannot link {source.issue_id} to itself")
    remove, caller, dry_run = (
        bool(opts.get("remove", False)),
        str(opts.get("caller", "tbhbdev")),
        bool(opts.get("dry_run", False)),
    )
    api = _client(client, f"{source.owner}/{source.repo}")
    s_data = _read_endpoint(api, source, version=opts.get("if_version"))
    t_data = _read_endpoint(
        api, target, is_pr=(relation == "pr"), version=opts.get("target_version")
    )
    if relation != "pr" and s_data["id"] == t_data["id"]:
        _refuse(f"cannot link {source.issue_id} to itself")
    if relation in {"parent", "blocked-by", "blocking", "duplicate-of"} and (
        "pull_request" in s_data or "pull_request" in t_data
    ):
        _refuse("pull request cannot be an issue edge; use --pr")
    s_repo, t_repo = f"{source.owner}/{source.repo}", f"{target.owner}/{target.repo}"
    s_vis = _visibility(api, s_repo)
    t_vis = s_vis if s_repo == t_repo else _visibility(api, t_repo)
    if (
        relation in {"blocked-by", "duplicate-of", "related", "pr"}
        and s_vis == "PUBLIC"
        and t_vis != "PUBLIC"
    ) or (relation == "blocking" and t_vis == "PUBLIC" and s_vis != "PUBLIC"):
        _refuse(f"public issue cannot reference non-public {target.issue_id}")
    merged = False
    if relation == "pr":
        merged = bool(t_data.get("merged")) or t_data.get("merged_at") is not None
        if (
            not remove
            and str(t_data.get("state", "")).lower() == "closed"
            and not merged
        ):
            _refuse(
                f"PR {target.issue_id} is closed without merge; "
                "only a merge satisfies a PR prerequisite"
            )
    _apply_link(
        api, (source, target), (s_data, t_data), relation, (remove, caller, dry_run)
    )
    kind, f_edge, i_edge = _EDGES[relation]
    f_ref, t_ref = (target, source) if relation == "blocking" else (source, target)
    result: Json = {
        "action": "remove" if remove else "set",
        "kind": kind,
        "direction": relation,
        "dry_run": dry_run,
        "endpoints": {
            "source": {"ref": source.issue_id, "id": s_data["id"]},
            "target": {"ref": target.issue_id, "id": t_data["id"]},
        },
        "forward": {"from": f_ref.issue_id, "to": t_ref.issue_id, "edge": f_edge},
        "inverse": {"from": t_ref.issue_id, "to": f_ref.issue_id, "edge": i_edge},
    }
    if relation == "pr":
        result["satisfied"] = merged
    return result
