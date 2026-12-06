"""Check a live GitHub issue against its type schema, area label, and parent."""

import json
import re
import subprocess  # nosec B404
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
from urllib.parse import urlparse

from tbhbdev import content_vet
from tbhbdev.content.issue_client import GhClient
from tbhbdev.content.issues import IssueRef

if TYPE_CHECKING:
    from pathlib import Path

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_ERROR = 2

_REFERENCE = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>[1-9][0-9]*)")
_AREA_LABEL = re.compile(r"^area:[a-z0-9][a-z0-9-]*(/[a-z0-9][a-z0-9-]*)*$")
_PARENT_TYPES = {"feature": "Epic", "epic": "Initiative"}


@dataclass(frozen=True)
class CheckFinding:
    """One finding from checking a live GitHub issue."""

    rule: str
    section: str
    severity: str
    message: str


class _CheckError(Exception):
    """Error preventing a complete issue check."""

    def __init__(self, finding: CheckFinding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def _emit(
    outcome: str,
    findings: list[CheckFinding],
    *,
    json_output: bool,
    schemas: Path,
) -> int:
    if json_output:
        payload = {
            "schema_version": content_vet.SCHEMA_VERSION,
            "outcome": outcome,
            "findings": [
                {
                    "rule": f.rule,
                    "section": f.section,
                    "severity": f.severity,
                    "message": f.message,
                }
                for f in findings
            ],
        }
        print(json.dumps(payload))
    else:
        pinned = schemas == content_vet.SCHEMAS
        version = f"version {content_vet.SCHEMA_VERSION}" if pinned else schemas
        print(f"schema: {version}")
        for f in findings:
            print(f"{f.severity} {f.rule} [{f.section}] {f.message}")
        print(f"outcome: {outcome}")
    if outcome == "pass":
        return EXIT_PASS
    if outcome == "fail":
        return EXIT_FAIL
    return EXIT_ERROR


def _issue_type_name(issue: dict[str, object]) -> str | None:
    issue_type = issue.get("type")
    name = issue_type.get("name") if isinstance(issue_type, dict) else None
    return name if isinstance(name, str) else None


def _check_area_label(labels: object) -> list[CheckFinding]:
    if not isinstance(labels, list):
        return [
            CheckFinding("area-label", "labels", "error", "Invalid labels payload.")
        ]
    names: list[str] = []
    for item in cast("list[object]", labels):
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            names.append(item["name"])
        elif isinstance(item, str):
            names.append(item)
    area_labels = [name for name in names if name.startswith("area:")]
    if len(area_labels) == 0:
        return [
            CheckFinding(
                "area-label", "labels", "error", "Issue must have one area label."
            )
        ]
    if len(area_labels) > 1:
        return [
            CheckFinding(
                "area-label",
                "labels",
                "error",
                "Issue must have exactly one area label.",
            )
        ]
    if not _AREA_LABEL.fullmatch(area_labels[0]):
        return [
            CheckFinding(
                "area-label",
                "labels",
                "error",
                f"Invalid area label: {area_labels[0]}.",
            )
        ]
    return []


def _check_parent(
    client: GhClient, issue: dict[str, object], kind: str
) -> list[CheckFinding]:
    expected = _PARENT_TYPES.get(kind)
    if expected is None:
        return []
    parent_url = issue.get("parent_issue_url")
    if parent_url is None or parent_url == "":
        return [
            CheckFinding(
                "parent-type", "parent", "error", f"Parent must be an {expected}."
            )
        ]
    if not isinstance(parent_url, str):
        msg = "Invalid parent_issue_url from API."
        raise TypeError(msg)
    parent_path = urlparse(parent_url).path
    if not parent_path.startswith("/repos/"):
        msg = f"Invalid parent_issue_url path: {parent_path}"
        raise ValueError(msg)
    parent_issue = client.rest("GET", parent_path)
    if not isinstance(parent_issue, dict):
        msg = "Invalid parent issue payload from API."
        raise TypeError(msg)
    parent_type = _issue_type_name(parent_issue)
    if (parent_type or "").casefold() != expected.casefold():
        return [
            CheckFinding(
                "parent-type", "parent", "error", f"Parent must be an {expected}."
            )
        ]
    return []


def _lint_findings(
    title: str, body: str, kind: str, schemas: Path
) -> list[CheckFinding]:
    text = f"# {title}\n\n{body}"
    lint_result = content_vet.lint(text, kind, schemas)
    findings = [
        CheckFinding(f.code, content_vet.section(f), "error", f.message)
        for f in lint_result.refusals
    ]
    findings.extend(
        CheckFinding(f.code, content_vet.section(f), "warning", f.message)
        for f in lint_result.warnings
    )
    return findings


def _evaluate(source: str, schemas: Path) -> list[CheckFinding]:
    match = _REFERENCE.fullmatch(source)
    if match is None:
        raise _CheckError(
            CheckFinding(
                "reference", "reference", "error", f"Invalid issue reference: {source}"
            )
        )
    ref = IssueRef(match["owner"], match["repo"], int(match["number"]))
    client = GhClient()
    issue = client.rest("GET", ref.path)
    if not isinstance(issue, dict) or not isinstance(issue.get("title"), str):
        raise _CheckError(
            CheckFinding("api-error", "api", "error", "Invalid issue payload from API.")
        )
    raw_body = issue.get("body")
    if raw_body is not None and not isinstance(raw_body, str):
        raise _CheckError(
            CheckFinding("api-error", "api", "error", "Invalid issue body from API.")
        )
    type_name = _issue_type_name(issue)
    kind = (type_name or "").casefold()
    if kind not in content_vet.WORK_VARIANTS:
        raise _CheckError(
            CheckFinding(
                "issue-type",
                "type",
                "error",
                f"Unknown or missing issue type: {type_name!r}.",
            )
        )
    findings = _lint_findings(issue["title"], raw_body or "", kind, schemas)
    findings.extend(_check_area_label(issue.get("labels", [])))
    findings.extend(_check_parent(client, issue, kind))
    return findings


def run(
    source: str,
    *,
    json_output: bool = False,
    schemas: Path = content_vet.SCHEMAS,
) -> int:
    """Check a live GitHub issue against its type schema, area label, and parent."""
    try:
        findings = _evaluate(source, schemas)
    except _CheckError as exc:
        return _emit(
            "error",
            [exc.finding],
            json_output=json_output,
            schemas=schemas,
        )
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        RuntimeError,
        TypeError,
    ) as exc:
        return _emit(
            "error",
            [CheckFinding("api-error", "api", "error", str(exc))],
            json_output=json_output,
            schemas=schemas,
        )
    outcome = "fail" if any(f.severity == "error" for f in findings) else "pass"
    return _emit(outcome, findings, json_output=json_output, schemas=schemas)
