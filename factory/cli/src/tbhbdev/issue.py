"""Issue staging commands."""

import argparse
import re
import subprocess  # nosec B404
import sys
from pathlib import Path

from tbhbdev import content_vet, issue_import
from tbhbdev.content.issues import GhClient, IssueRef
from tbhbdev.pull_request.frontmatter import FrontmatterError, parse_frontmatter
lazy from tbhbdev.pull_request import close

_REFERENCE = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>[1-9][0-9]*)")


def main(argv: list[str], prog: str) -> int:
    """Check staged issue blocks, lint a draft, or run an issue write or close."""
    if argv[:1] not in (["import"], ["lint"]):
        return close.main(["issue", *argv], prog=prog)
    parser = argparse.ArgumentParser(prog=prog, description="Work with issue drafts.")
    commands = parser.add_subparsers(dest="command", required=True)
    lint = commands.add_parser("lint", help="Lint a draft or an issue.")
    lint.add_argument(
        "source", help="A draft file, - for standard input, or owner/repo#N."
    )
    lint.add_argument("--type", choices=sorted(content_vet.WORK_VARIANTS))
    lint.add_argument("--schemas", type=Path, default=content_vet.SCHEMAS)
    stage = commands.add_parser("import", help="Check staged issue blocks.")
    stage.add_argument("file", type=Path)
    stage.add_argument("--check", action="store_true", required=True)
    args = parser.parse_args(argv)
    if args.command == "lint":
        return _lint(args, prog)
    try:
        blocks, findings = issue_import.read(args.file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        print(f"{prog}: cannot read issue blocks: {exc}", file=sys.stderr)
        return 2
    findings.extend(issue_import.check(blocks))
    for finding in findings:
        print(f"Refused {finding}", file=sys.stderr)
    for block in blocks.values():
        if issue_import.title_warning(block):
            print(f"Warning {block.id}: title shape", file=sys.stderr)
    if findings:
        return 1
    print(f"Checked {len(blocks)} issue blocks.")
    return 0


def _read(source: str) -> tuple[str, str | None]:
    """Return the text to lint and the type the source names, if any."""
    if source == "-":
        return sys.stdin.read(), None
    match = _REFERENCE.fullmatch(source)
    if match is None:
        return Path(source).read_text(encoding="utf-8"), None
    ref = IssueRef(match["owner"], match["repo"], int(match["number"]))
    issue = GhClient().rest("GET", ref.path)
    issue_type = issue.get("type")
    name = issue_type.get("name") if isinstance(issue_type, dict) else None
    return f"# {issue['title']}\n\n{issue.get('body') or ''}", name


def _lint_text(text: str, kind: str, schemas: Path) -> content_vet.CheckResult:
    try:
        metadata, body = parse_frontmatter(text)
    except FrontmatterError as exc:
        return content_vet.CheckResult((content_vet.Finding("draft", "", str(exc)),))
    if metadata is not None and not isinstance(metadata, dict):
        return content_vet.CheckResult(
            (content_vet.Finding("draft", "", "Frontmatter must be a mapping."),)
        )
    return content_vet.lint(body, kind, schemas, metadata=metadata)


def _lint(args: argparse.Namespace, prog: str) -> int:
    try:
        text, named = _read(args.source)
    except (OSError, UnicodeError, subprocess.CalledProcessError, ValueError) as exc:
        print(f"{prog}: cannot read the issue text: {exc}", file=sys.stderr)
        return 2
    kind = (args.type or named or "").casefold()
    if kind not in content_vet.WORK_VARIANTS:
        print(f"{prog}: give --type for this source", file=sys.stderr)
        return 2
    schemas: Path = args.schemas
    result = _lint_text(text, kind, schemas)
    pinned = schemas == content_vet.SCHEMAS
    version = f"version {content_vet.SCHEMA_VERSION}" if pinned else schemas
    print(f"schema: {version}")
    for severity, findings in (
        ("error", result.refusals),
        ("warning", result.warnings),
    ):
        for finding in findings:
            section = content_vet.section(finding)
            print(f"{severity} {finding.code} [{section}] {finding.message}")
    print(f"{len(result.refusals)} errors, {len(result.warnings)} warnings.")
    return 1 if result.refusals else 0
