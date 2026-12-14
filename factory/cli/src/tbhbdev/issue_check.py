"""Validate issue drafts and check live GitHub issues."""

import importlib.metadata
import json
import os
import re
import shlex
import subprocess  # nosec B404
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import NoReturn, cast
from urllib.parse import urlparse

from tbhbdev.content import issues, org_fields, vet
from tbhbdev.content.issue.read import qualified_ref
from tbhbdev.content.issue_client import GitHubClient
from tbhbdev.content.issues import IssueRef
from tbhbdev.identity import trailers
from tbhbdev.pull_request import attribution as pr_attribution
from tbhbdev.pull_request import prose as pr_prose
from tbhbdev.pull_request.frontmatter import FrontmatterError, parse_frontmatter
lazy from tbhbdev.support.json import JSON

EXIT_PASS, EXIT_FAIL, EXIT_ERROR = 0, 1, 2
LINT_PATH = Path(".github") / "ISSUE_CHECK_COMMENT.md"
_REFERENCE = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>[1-9][0-9]*)")
_AREA_LABEL = re.compile(r"^area:[a-z0-9][a-z0-9-]*(/[a-z0-9][a-z0-9-]*)*$")
_PARENT_TYPES = {"feature": "Epic", "epic": "Initiative"}
# Types enabled by default for the issues app.
APP_TYPES = frozenset({"Initiative", "Epic", "Feature", "Defect", "Chore", "Task"})
_HELD_READINESS = frozenset({"Parked", "Needs info"})
_LEADING_H1 = re.compile(r"\s*# [^\n]*(?:\n\s*|$)")
_COMMENT_MARKER = "<!-- tbhbdev:issue-check -->"
_RECEIPT_MARKER_LINES = re.compile(
    r"^<!-- tbhbdev-[a-z]+(?:-[a-z]+)*:[0-9A-Za-z_-]+ -->[ \t]*\n?",
    re.MULTILINE,
)


def _app_checks(type_name: str | None) -> bool:
    return type_name in APP_TYPES or (
        type_name == "Plan" and os.environ.get("TBHBDEV_PLAN_ISSUE_CHECK_EVENTS") == "1"
    )


def lint_draft(
    text: str,
    kind: str,
    schemas: Path,
    *,
    title: str | None = None,
    check_metadata: bool = True,
) -> vet.CheckResult:
    """Lint issue text with optional YAML frontmatter.

    Without `check_metadata`, retained frontmatter is parsed but not checked,
    as `issue create` checks only the body.
    """
    try:
        # GitHub keeps the CRLF line ends of an issue edited on the web.
        metadata, body = parse_frontmatter(text.replace("\r\n", "\n"))
    except FrontmatterError as exc:
        return vet.CheckResult((vet.Finding("draft", "", str(exc)),))
    if metadata is not None and not isinstance(metadata, dict):
        return vet.CheckResult(
            (vet.Finding("draft", "", "Frontmatter must be a mapping."),)
        )
    while footer := trailers.last_paragraph(body):
        stripped = trailers.LLM_LINES.sub("", footer)
        if _RECEIPT_MARKER_LINES.sub("", stripped).strip():
            break
        lines = body.rstrip().splitlines(keepends=True)
        footer_lines = len(footer.splitlines())
        body = "".join(lines[:-footer_lines]).rstrip()
    if title is not None:
        title_line = f"# {' '.join(title.splitlines()).strip()}"
        # The GitHub title is current: it replaces a retained draft heading,
        # which a retitle leaves stale, so the body keeps exactly one H1.
        heading = _LEADING_H1.match(body)
        body = f"{title_line}\n\n{body[heading.end() :] if heading else body}"
    return vet.lint(
        body, kind, schemas, metadata=metadata, check_metadata=check_metadata
    )


@dataclass(frozen=True)
class CheckFinding:
    """One finding from checking a live GitHub issue."""

    rule: str
    section: str
    severity: str
    message: str


class _CheckError(Exception):
    def __init__(self, finding: CheckFinding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def _fail(rule: str, section: str, message: str) -> NoReturn:
    raise _CheckError(CheckFinding(rule, section, "error", message))


def _api_error_message(exc: Exception) -> str:
    if isinstance(exc, subprocess.CalledProcessError):
        command = shlex.join(exc.cmd)
        detail = " ".join((exc.stderr or "").split()) or f"exit {exc.returncode}"
        return f"{command}: {detail}"
    return str(exc)


def _emit(
    outcome: str, findings: list[CheckFinding], *, json_output: bool, schemas: Path
) -> int:
    if json_output:
        payload = {
            "schema_version": vet.SCHEMA_VERSION,
            "outcome": outcome,
            "findings": [asdict(f) for f in findings],
        }
        print(json.dumps(payload))
    else:
        pinned = schemas == vet.SCHEMAS
        ver = f"version {vet.SCHEMA_VERSION}" if pinned else schemas
        print(f"schema: {ver}")
        for f in findings:
            print(f"{f.severity} {f.rule} [{f.section}] {f.message}")
        print(f"outcome: {outcome}")
    return {"pass": EXIT_PASS, "fail": EXIT_FAIL}.get(outcome, EXIT_ERROR)


def issue_type_name(issue: JSON) -> str | None:
    issue_type = issue.get("type")
    name = issue_type.get("name") if isinstance(issue_type, dict) else None
    return name if isinstance(name, str) else None


def _check_area_label(labels: object) -> list[CheckFinding]:
    if not isinstance(labels, list):
        msg = "Invalid labels payload."
        return [CheckFinding("area-label", "labels", "error", msg)]
    names = [
        item["name"]
        if isinstance(item, dict) and isinstance(item.get("name"), str)
        else item
        for item in cast("list[object]", labels)
        if isinstance(item, str)
        or (isinstance(item, dict) and isinstance(item.get("name"), str))
    ]
    areas = [n for n in names if isinstance(n, str) and n.startswith("area:")]
    if len(areas) != 1:
        msg = "Issue must have exactly one area label."
        return [CheckFinding("area-label", "labels", "error", msg)]
    if not _AREA_LABEL.fullmatch(areas[0]):
        msg = f"Invalid area label: {areas[0]}."
        return [CheckFinding("area-label", "labels", "error", msg)]
    return []


def _check_parent(client: GitHubClient, issue: JSON, kind: str) -> list[CheckFinding]:
    expected = _PARENT_TYPES.get(kind)
    if expected is None:
        return []
    parent_url = issue.get("parent_issue_url")
    if parent_url is None or parent_url == "":
        if kind == "feature":
            return []
        msg = f"Parent must be an {expected}."
        return [CheckFinding("parent-type", "parent", "error", msg)]
    if not isinstance(parent_url, str):
        _fail("api-error", "api", "Invalid parent_issue_url from API.")
    parent_path = urlparse(parent_url).path
    if not parent_path.startswith("/repos/"):
        _fail("api-error", "api", f"Invalid parent_issue_url path: {parent_path}")
    parent_issue = client.rest("GET", parent_path)
    if not isinstance(parent_issue, dict):
        _fail("api-error", "api", "Invalid parent issue payload from API.")
    if (issue_type_name(parent_issue) or "").casefold() != expected.casefold():
        msg = f"Parent must be an {expected}."
        return [CheckFinding("parent-type", "parent", "error", msg)]
    return []


def _plan_readiness(
    ref: IssueRef, client: GitHubClient, issue: JSON, *, passed: bool
) -> tuple[list[CheckFinding], str | None]:
    """Return the readiness warning and the target to write, without writing."""
    target = "Ready" if passed else "Draft"
    fields = org_fields.read_org_fields(ref, client=client)
    current = fields.get("Readiness")
    held = current.value if current is not None else None
    if issue.get("state") == "closed":
        msg = "Readiness not set: the issue is closed."
        return [CheckFinding("readiness", "readiness", "warning", msg)], None
    can_ready_change = passed and issue_type_name(issue) == "Change"
    if held in _HELD_READINESS and (held != "Needs info" or not can_ready_change):
        msg = f"Readiness not set: the issue is {held}."
        return [CheckFinding("readiness", "readiness", "warning", msg)], None
    if current is not None and current.value == target:
        return [], None
    return [], target


def _comment_trailer() -> str:
    value = pr_attribution.posting_value(os.environ)
    if value is not None:
        return value
    try:
        ver = importlib.metadata.version("tbhbdev")
    except importlib.metadata.PackageNotFoundError:
        ver = "0"
    return f"tbhbdev command=issue-check;version={ver}"


def _format_comment(findings: list[CheckFinding], *, passed: bool) -> str:
    if passed:
        body = f"{_COMMENT_MARKER}\nIssue check resolved."
    else:
        lines = [f"- {f.severity} {f.rule} [{f.section}] {f.message}" for f in findings]
        body = f"{_COMMENT_MARKER}\nIssue check failed:\n\n" + "\n".join(lines)
    return trailers.ensure_generated_trailer(body, _comment_trailer())


def _find_check_comment(ref: IssueRef, client: GitHubClient) -> tuple[int, str] | None:
    comments = client.rest("GET", f"{ref.path}/comments")
    if not isinstance(comments, list):
        _fail("api-error", "api", "Invalid comments payload from API.")
    for item in comments:
        if (
            isinstance(item, dict)
            and isinstance(item.get("id"), int)
            and isinstance(item.get("body"), str)
            and _COMMENT_MARKER in item["body"].splitlines()
        ):
            return item["id"], item["body"]
    return None


def _same_comment(existing: str, desired: str) -> bool:
    return (
        trailers.LLM_LINES.sub("", existing).strip()
        == trailers.LLM_LINES.sub("", desired).strip()
    )


def _vet_prose(body: str) -> None:
    """Refuse a comment body that Vale flags as an error, before any request."""
    problems = pr_prose.lint(
        body.splitlines(), 1, path=LINT_PATH, vale_only=True, drop=frozenset()
    )
    if problems:
        details = "; ".join(f"line {line}: {message}" for line, message in problems)
        message = f"issue check comment fails Vale: {details}"
        raise issues.Refused(message)


def _prepare_comment(
    ref: IssueRef,
    client: GitHubClient,
    issue: JSON,
    findings: list[CheckFinding],
    *,
    passed: bool,
) -> tuple[int | None, str] | None:
    """Lint the comment to write; return its id (None to create) and body."""
    if issue.get("state") == "closed":
        return None
    existing = _find_check_comment(ref, client)
    if passed and existing is None:
        return None
    desired = _format_comment(findings, passed=passed)
    if existing is not None and _same_comment(existing[1], desired):
        return None
    _vet_prose(desired)
    return (existing[0] if existing is not None else None), desired


def _write_comment(
    ref: IssueRef, client: GitHubClient, prepared: tuple[int | None, str] | None
) -> None:
    if prepared is None:
        return
    comment_id, desired = prepared
    if comment_id is None:
        issues.add_comment(ref, desired, client=client, caller="issue-check")
    else:
        issues.update_comment(
            ref, comment_id, desired, client=client, caller="issue-check"
        )


def _write_updates(
    ref: IssueRef,
    client: GitHubClient,
    app: str,
    target: str | None,
    prepared: tuple[int | None, str] | None,
) -> None:
    if target is None and prepared is None:
        return
    client.configure(f"{ref.owner}/{ref.repo}", app=app)
    if target is not None:
        org_fields.set_work_field(ref, "Readiness", target, org_fields, client=client)
    _write_comment(ref, client, prepared)


def _evaluate(
    source: str,
    schemas: Path,
    *,
    set_readiness: bool = False,
    comment: bool = False,
) -> list[CheckFinding]:
    match = _REFERENCE.fullmatch(source)
    if match is None:
        _fail("reference", "reference", f"Invalid issue reference: {source}")
    ref = IssueRef(match["owner"], match["repo"], int(match["number"]))
    client = GitHubClient()
    issue = client.rest("GET", ref.path)
    if not isinstance(issue, dict) or not isinstance(issue.get("title"), str):
        _fail("api-error", "api", "Invalid issue payload from API.")
    raw_body = issue.get("body")
    if raw_body is not None and not isinstance(raw_body, str):
        _fail("api-error", "api", "Invalid issue body from API.")
    type_name = issue_type_name(issue)
    kind = (type_name or "").casefold()
    if kind not in vet.WORK_VARIANTS:
        _fail("issue-type", "type", f"Unknown or missing issue type: {type_name!r}.")
    app = "requests" if type_name == "Change" else "issues"
    if (set_readiness or comment) and app == "issues" and not _app_checks(type_name):
        _fail("issue-type", "type", f"The issues app cannot write a {type_name} issue.")
    body = (raw_body or "").rstrip()
    lint = lint_draft(body, kind, schemas, title=issue["title"], check_metadata=False)
    findings = [
        CheckFinding(f.code, vet.section(f), "error", f.message) for f in lint.refusals
    ]
    findings.extend(
        CheckFinding(f.code, vet.section(f), "warning", f.message)
        for f in lint.warnings
    )
    findings.extend(_check_area_label(issue.get("labels", [])))
    findings.extend(_check_parent(client, issue, kind))
    target = None
    if set_readiness:
        passed = not any(f.severity == "error" for f in findings)
        warnings, target = _plan_readiness(ref, client, issue, passed=passed)
        findings.extend(warnings)
    prepared = None
    if comment:
        passed = not any(f.severity == "error" for f in findings)
        prepared = _prepare_comment(ref, client, issue, findings, passed=passed)
    _write_updates(ref, client, app, target, prepared)
    return findings


def run(
    source: str,
    *,
    json_output: bool = False,
    schemas: Path = vet.SCHEMAS,
    set_readiness: bool = False,
    comment: bool = False,
) -> int:
    """Check a live GitHub issue against its type schema, area label, and parent.

    With `set_readiness`, a pass sets Readiness Ready and a fail sets Draft.
    With `comment`, keeps one validation comment edited in place and resolved on pass.
    An error outcome writes nothing.
    """
    try:
        findings = _evaluate(
            source, schemas, set_readiness=set_readiness, comment=comment
        )
    except _CheckError as exc:
        return _emit("error", [exc.finding], json_output=json_output, schemas=schemas)
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        RuntimeError,
        TypeError,
        issues.Refused,
    ) as exc:
        return _emit(
            "error",
            [CheckFinding("api-error", "api", "error", _api_error_message(exc))],
            json_output=json_output,
            schemas=schemas,
        )
    outcome = "fail" if any(f.severity == "error" for f in findings) else "pass"
    return _emit(outcome, findings, json_output=json_output, schemas=schemas)


def skip_other_type(source: str, prog: str) -> int | None:
    """Return an exit code when the issue is not a type the check handles."""
    if (ref := qualified_ref(source)) is None:
        print(f"{prog}: expected owner/repo#N, got {source!r}", file=sys.stderr)
        return 2
    try:
        found = GitHubClient().rest("GET", ref.path)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        detail = _api_error_message(exc)
        print(f"{prog}: cannot read the issue type: {detail}", file=sys.stderr)
        return 2
    type_name = issue_type_name(found)
    if _app_checks(type_name):
        return None
    print(f"skipped: {type_name or 'untyped'} issues are not checked")
    return 0
