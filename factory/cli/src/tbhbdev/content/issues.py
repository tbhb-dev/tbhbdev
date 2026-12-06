"""Scan and audit GitHub issue and project writes."""

import hashlib
import os
import re
import subprocess  # nosec B404
import tomllib
import uuid
from contextlib import ExitStack, suppress
from dataclasses import asdict, replace
from html import unescape
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, cast
from urllib.parse import unquote

from tbhbdev import content_vet
from tbhbdev.content import issue_create, issue_journal, issue_relationships
from tbhbdev.content.issue_client import Client, GhClient, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content_model import (
    Json,
    Refused,
    normalize,
    render_issue_body,
    split_issue_record,
)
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
    "is_pilot_repo",
    "link_dependency",
    "link_sub_issue",
    "mark_receipt_unfinished",
    "parse_template",
    "unlink_dependency",
    "unlink_sub_issue",
    "validate_template",
]

ADD_ITEM = issue_journal.ADD_ITEM
SET_FIELD = issue_journal.SET_FIELD

_VAULT_ONLY_REPO = "tbhb-dev/tbhbdev"
_OPAQUE_MARKER_LINE = re.compile(r"\n*<!-- tbhbdev-issue:[0-9a-f]+ -->\s*\Z")
_READ_PROJECT_ITEM = (
    "query($item: ID!) { node(id: $item) { ... on ProjectV2Item {"
    " id fieldValues(first: 20) { nodes {"
    " ... on ProjectV2ItemFieldTextValue"
    " { text field { ... on ProjectV2FieldCommon { id name } } }"
    " ... on ProjectV2ItemFieldSingleSelectValue"
    " { name field { ... on ProjectV2FieldCommon { id name } } }"
    " ... on ProjectV2ItemFieldNumberValue"
    " { number field { ... on ProjectV2FieldCommon { id name } } }"
    " ... on ProjectV2ItemFieldDateValue"
    " { date field { ... on ProjectV2FieldCommon { id name } } }"
    " ... on ProjectV2ItemFieldIterationValue"
    " { title field { ... on ProjectV2FieldCommon { id name } } }"
    " } } } } }"
)


def _refuse(message: str) -> NoReturn:
    raise Refused(message)


def _pilot_repos() -> list[str] | None:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    cfg = Path(base) / "tbhbdev" / "config.toml"
    if not cfg.is_file():
        return None
    try:
        data = tomllib.loads(cfg.read_bytes().decode("utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        _refuse(f"{cfg}: cannot read config: {exc}")
    section = data.get("issues")
    if section is None:
        return None
    if not isinstance(section, dict):
        _refuse(f"{cfg}: [issues] must be a table")
    pilot = section.get("pilot")
    if pilot is None:
        return None
    entries = cast("list[object]", pilot) if isinstance(pilot, list) else []
    if not entries or not all(isinstance(e, str) and e for e in entries):
        _refuse(f"{cfg}: [issues] pilot must be a non-empty list of strings")
    return [str(e) for e in entries]


def is_pilot_repo(repo: str) -> bool:
    """Return whether ``repo`` is enabled in the configured ``[issues] pilot``."""
    pilot = _pilot_repos()
    return pilot is not None and repo in pilot


def _check_pilot(repo: str) -> None:
    pilot = _pilot_repos()
    if pilot is not None:
        if repo not in pilot:
            _refuse(f"repository {repo} is outside the configured pilot")
    elif repo == _VAULT_ONLY_REPO:
        _refuse(
            f"{_VAULT_ONLY_REPO} uses the local vault as its issue tracker; "
            "create a local issue file instead of a GitHub issue"
        )


def _unquote(raw: str) -> str:
    text = raw.strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return text[1:-1]
    return text


def parse_template(text: str) -> tuple[dict[str, object], str | None, str]:
    """Parse template YAML-subset frontmatter, leading H1 title, and body."""
    metadata: dict[str, object] = {}
    body = text
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end == -1:
            _refuse("unterminated template frontmatter")
        body = text[end + 5 :]
        key_name: str | None = None
        for line in text[4:end].splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if line.startswith((" ", "\t", "- ")) and key_name is not None:
                stripped = line.strip()
                if stripped.startswith("- "):
                    cast("list[str]", metadata.setdefault(key_name, [])).append(
                        _unquote(stripped[2:])
                    )
                elif ":" in stripped:
                    sk, _, sv = stripped.partition(":")
                    cast("dict[str, str]", metadata.setdefault(key_name, {}))[
                        sk.strip()
                    ] = _unquote(sv)
                continue
            k, sep, raw = line.partition(":")
            if not sep:
                _refuse(f"invalid template frontmatter line: {line}")
            key_name, val = k.strip(), raw.strip()
            if val.startswith("[") and val.endswith("]"):
                metadata[key_name] = [
                    _unquote(p) for p in val[1:-1].split(",") if p.strip()
                ]
            elif val:
                metadata[key_name] = _unquote(val)
    stripped_body = body.lstrip("\n")
    title: str | None = None
    if stripped_body.startswith("# "):
        first, _, rest = stripped_body.partition("\n")
        title, body = first[2:].strip(), rest.lstrip("\n")
    return metadata, title, body


def validate_template(
    title: str, body: str, issue_type: str, metadata: dict[str, object]
) -> None:
    """Validate a templated issue against its CUE schema."""
    kind = issue_type.casefold()
    if kind not in content_vet.WORK_VARIANTS:
        _refuse(f"unsupported typed issue kind: {issue_type}")
    result = content_vet.lint(
        f"# {title}\n\n{body}", kind, content_vet.SCHEMAS, metadata=metadata or None
    )
    if result.refusals:
        _refuse("\n".join(format_refusal(f) for f in result.refusals))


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


def _reserve_uuid(journal: issue_journal.IssueJournal, request_id: str) -> str:
    key = hashlib.sha256(request_id.encode("utf-8")).hexdigest()
    path = journal.root / f"uuid-{key}.txt"
    if path.is_file():
        return path.read_text(encoding="utf-8").strip()
    reserved = str(uuid.uuid4())
    path.write_text(reserved + "\n", encoding="utf-8")
    return reserved


def _extract_names(raw: object, key: str) -> set[str]:
    if not isinstance(raw, list):
        return set()
    names: set[str] = set()
    for entry in cast("list[object]", raw):
        if isinstance(entry, str):
            names.add(entry)
        elif isinstance(entry, dict) and isinstance(val := entry.get(key), str):
            names.add(val)
    return names


def _expected_field_text(value: Json) -> str | None:
    for key in ("text", "name", "title", "date"):
        if isinstance(value.get(key), str):
            return cast("str", value[key])
    if isinstance(value.get("number"), (int, float)):
        return str(value["number"])
    return None


def _read_project_fields(api: Client, item_id: str) -> dict[str, str]:
    response = api.graphql(_READ_PROJECT_ITEM, {"item": item_id})
    data = response.get("data")
    node = data.get("node") if isinstance(data, dict) else None
    fv = node.get("fieldValues") if isinstance(node, dict) else None
    nodes = fv.get("nodes") if isinstance(fv, dict) else None
    if not isinstance(nodes, list):
        _refuse("cannot read back project item fields")
    actual: dict[str, str] = {}
    for entry in cast("list[object]", nodes):
        if not isinstance(entry, dict) or not isinstance(
            fm := entry.get("field"), dict
        ):
            continue
        if (text_val := _expected_field_text(cast("Json", entry))) is None:
            continue
        for key in (fm.get("id"), fm.get("name")):
            if isinstance(key, str) and key:
                actual[key] = text_val
    return actual


def _verify_fields(
    api: Client,
    ref: IssueRef,
    expected: dict[str, object],
    record: dict[str, object],
    receipt: issue_journal.IssueReceipt | None,
) -> None:
    fields = cast("ProjectFields | None", expected.get("fields"))
    if not fields:
        return
    project = cast("str | None", expected.get("project"))
    if project is not None:
        item_id = receipt.data.get("project_item_id") if receipt else None
        if not isinstance(item_id, str) or not item_id:
            _refuse(f"returned issue {ref.issue_id} missing project item ID")
        actual_fields = _read_project_fields(api, item_id)
    else:
        rf = record.get("fields")
        actual_fields = (
            {str(k): str(v) for k, v in cast("dict[object, object]", rf).items()}
            if isinstance(rf, dict)
            else {}
        )
    for fk, fv in fields.items():
        want, got = _expected_field_text(fv), actual_fields.get(fk)
        if want is not None and got != want:
            _refuse(
                f"returned issue {ref.issue_id} field {fk!r} mismatch: "
                f"expected {want!r}, got {got!r}"
            )


def _verify_created_issue(
    api: Client,
    ref: IssueRef,
    expected: dict[str, object],
    receipt: issue_journal.IssueReceipt | None,
) -> dict[str, object]:
    created = api.rest("GET", ref.path)
    if not isinstance(created, dict) or not isinstance(
        created_body := created.get("body"), str
    ):
        _refuse(f"returned issue {ref.issue_id} is missing body")
    if (
        receipt is not None
        and f"<!-- tbhbdev-issue:{receipt.opaque_marker} -->" not in created_body
    ):
        _refuse(f"returned issue {ref.issue_id} is missing opaque marker")
    try:
        _, record = split_issue_record(_OPAQUE_MARKER_LINE.sub("", created_body))
    except (TypeError, ValueError) as exc:
        _refuse(f"returned issue {ref.issue_id} has invalid record: {exc}")
    if not isinstance(record, dict) or record.get("id") != expected["uuid"]:
        _refuse(
            f"returned issue {ref.issue_id} is missing reserved ID {expected['uuid']}"
        )
    if created.get("title") != expected["title"]:
        _refuse(f"returned issue {ref.issue_id} title mismatch")
    raw_type = created.get("type")
    if (raw_type.get("name") if isinstance(raw_type, dict) else raw_type) != expected[
        "type"
    ]:
        _refuse(f"returned issue {ref.issue_id} type mismatch")
    if missing := [
        x
        for x in cast("list[str]", expected["labels"])
        if x not in _extract_names(created.get("labels"), "name")
    ]:
        _refuse(f"returned issue {ref.issue_id} missing labels: {missing}")
    if missing_a := [
        x
        for x in cast("list[str]", expected["assignees"])
        if x not in _extract_names(created.get("assignees"), "login")
    ]:
        _refuse(f"returned issue {ref.issue_id} missing assignees: {missing_a}")
    _verify_fields(api, ref, expected, record, receipt)
    return created


def mark_receipt_unfinished(
    receipt_dict: dict[str, object], step: str
) -> dict[str, object]:
    """Return a copy of a JSON receipt updated to name an unfinished step."""
    pending = list(cast("list[str]", receipt_dict.get("pending_steps", [])))
    if step not in pending:
        pending.append(step)
    return {**receipt_dict, "status": "pending", "pending_steps": pending}


def create_issue(  # noqa: PLR0913 -- Public plugin interface.
    repo: str,
    title: str,
    body: str,
    *,
    issue_type: str,
    labels: Sequence[str] = (),
    assignees: Sequence[str] = (),
    fields: ProjectFields | None = None,
    project: str | None = None,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
    verify: bool = False,
    request_id: str | None = None,
    receipt_out: dict[str, object] | None = None,
) -> IssueRef | Json:
    _check_pilot(repo)
    api = _client(client, repo, projects=project is not None)
    visibility = _visibility(api, repo)
    body = _outgoing_body(body)
    labels = list(labels)
    assignees = list(assignees)
    for text, what in (
        (title, "issue title"),
        (body, "issue body"),
        (issue_type, "issue type"),
        *((label, "issue label") for label in labels),
        *((login, "issue assignee") for login in assignees),
    ):
        _check_text(api, text, what, visibility, repo=repo)
    if project is not None and fields:
        _check_project_fields(api, project, fields)
    elif fields:
        for field in fields.values():
            if isinstance(value := field.get("text"), str):
                _check_text(api, value, "issue project field", visibility, repo=repo)

    if not (verify or request_id is not None):
        payload: Json = {
            "title": title,
            "body": body,
            "type": issue_type,
            "labels": labels,
        }
        if assignees:
            payload["assignees"] = assignees
        if dry_run:
            if project is not None:
                return {
                    "issue": payload,
                    "project": issue_journal.project_preview(
                        project, "<created-issue-node-id>", fields
                    ),
                }
            return payload
        return issue_create.create_issue(
            (api, repo, payload, caller), (project, fields)
        )

    return _create_checked_issue(
        (api, repo, title, body, issue_type, labels, assignees, caller),
        (fields, project, request_id, dry_run, receipt_out),
    )


def _create_checked_issue(
    issue_args: tuple[Client, str, str, str, str, list[str], list[str], str],
    opts: tuple[
        ProjectFields | None, str | None, str | None, bool, dict[str, object] | None
    ],
) -> IssueRef | Json:
    api, repo, title, body, issue_type, labels, assignees, caller = issue_args
    fields, project, request_id, dry_run, receipt_out = opts
    with ExitStack() as stack:
        active = issue_journal.current_request.get()
        if active is None:
            journal = issue_journal.IssueJournal()
            stack.enter_context(journal.request(request_id or f"create-{uuid.uuid4()}"))
            active = issue_journal.current_request.get()
        if active is None:
            _refuse("no active journal request")
        reserved_uuid = _reserve_uuid(active.journal, active.request_id)
        record: Json = {"id": reserved_uuid}
        if fields and project is None:
            record["fields"] = {
                k: v
                for k, val in fields.items()
                if (v := _expected_field_text(val)) is not None
            }
        payload: Json = {
            "title": title,
            "body": render_issue_body(body, record),
            "type": issue_type,
            "labels": labels,
        }
        if assignees:
            payload["assignees"] = assignees
        if dry_run:
            operations = ["create_issue"]
            if project is not None:
                operations.extend(issue_journal.project_steps(fields))
            operations.append("verify_issue")
            preview: Json = {
                "dry_run": True,
                "uuid": reserved_uuid,
                "operations": operations,
                "issue": payload,
            }
            if project is not None:
                preview["project"] = issue_journal.project_preview(
                    project, "<created-issue-node-id>", fields
                )
            return preview

        ref = issue_create.create_issue((api, repo, payload, caller), (project, fields))
        receipt = active.journal.receipt(active.request_id)
        try:
            created = _verify_created_issue(
                api,
                ref,
                {
                    "uuid": reserved_uuid,
                    "title": title,
                    "type": issue_type,
                    "labels": labels,
                    "assignees": assignees,
                    "fields": fields,
                    "project": project,
                },
                receipt,
            )
        except Refused:
            if receipt is not None and receipt_out is not None:
                unfinished = replace(
                    receipt,
                    status="pending",
                    pending_steps=(*receipt.pending_steps, "verify_issue"),
                )
                receipt_out["receipt"] = asdict(unfinished)
            raise
        if receipt_out is not None:
            rec_dict = asdict(receipt) if receipt is not None else {}
            receipt_out["receipt"] = rec_dict
            receipt_out["item"] = {
                "number": ref.number,
                "url": created.get(
                    "url",
                    f"https://github.com/{ref.owner}/{ref.repo}/issues/{ref.number}",
                ),
                "id": reserved_uuid,
                "opaque_marker": receipt.opaque_marker if receipt is not None else None,
                "title": title,
                "type": issue_type,
                "labels": labels,
                "assignees": assignees,
                "fields": {
                    k: _expected_field_text(v) for k, v in (fields or {}).items()
                },
                "receipt": rec_dict,
            }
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
