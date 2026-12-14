"""Validate normalized content with the pinned CUE schema evaluator."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from tbhbdev import cue_runtime
from tbhbdev.content.model import Refused, normalize
from tbhbdev.support.process import Outcome, Result, run
lazy from tbhbdev.support.json import JSON

SCHEMA_VERSION = 1
# Symlinks to factory/cli/schemas, which the wheel carries as files.
SCHEMAS = Path(__file__).resolve().parent.parent / "schemas"
_BODY = "{blocks: #Variant.blocks, metrics: #Variant.metrics, ...}"
WORK_VARIANTS = {
    "change",
    "chore",
    "decision",
    "defect",
    "epic",
    "feature",
    "imported",
    "incident",
    "initiative",
    "plan",
    "problem",
    "research",
    "spike",
    "task",
}
_PATTERNS = """{
    epic: #EpicShapeBan, feature: #FeatureShape, task: #TaskShape,
    defect: #DefectShape, ci: #CIRestatement
}"""
_PARENT_TYPES = {"feature": "Epic", "epic": "Initiative"}
_CUE_FIELD = re.compile(r'^((?:"(?:[^"\\]|\\.)*"|[^\s":])+): (.+)$')
_ACCEPTANCE = re.compile(r"acceptance(?:-criteria)?(?:-\d+)?")
_JOINED_CHECKS = re.compile(
    r"\band\s+(?:\w+\s+){0,3}(?:is|are|can|must|has|have|"
    r"(?:appear|display|export|load|open|return|save|send|show|update)s?)\b",
    re.IGNORECASE,
)
_GUIDES = {
    "ci-restatement": "CI already checks this; state the observable outcome instead",
    "epic-title": "Name the capability in a noun phrase, such as Report delivery.",
    "feature-title": "Name a role and action, such as Analysts can download reports.",
    "task-title": "Start with an action verb, such as Document the export endpoint.",
    "defect-title": "Describe the failure and when it occurs.",
    "joined-checks": "Write one acceptance criterion per observable outcome.",
    "parent-type": "Link the issue to a parent of the required type.",
    "unverified-type": "Use Draft for an issue that is not ready for work.",
    "unchecked-acceptance": "Complete and tick the acceptance boxes before closing.",
}


@dataclass(frozen=True)
class Finding:
    code: str
    path: str
    message: str


@dataclass(frozen=True)
class CheckResult:
    refusals: tuple[Finding, ...] = ()
    warnings: tuple[Finding, ...] = ()


def guide(finding: Finding) -> str:
    """Explain how to revise content that triggered a finding."""
    return _GUIDES.get(finding.code, "Revise the value to meet the schema constraint.")


def format_refusal(finding: Finding) -> str:
    """Render a diagnostic and its revision guidance."""
    location = f"{finding.path}: " if finding.path else ""
    return f"{location}{finding.message}\n{guide(finding)}"


def _cue(binary: Path, *arguments: str, data: str | None = None) -> Result:
    # The executable and schemas are trusted. Draft data goes on stdin.
    return run(
        [str(binary), *arguments],
        timeout=30,
        stdin=data.encode("utf-8") if data is not None else None,
    )


def _process_error(result: Result, binary: Path) -> CheckResult | None:
    if result.outcome is Outcome.TIMED_OUT:
        return CheckResult((Finding("cue", "", "CUE validation timed out."),))
    if result.outcome is Outcome.MISSING:
        return CheckResult((Finding("cue", "", f"{binary} is not installed."),))
    return None


def _cue_refusals(stderr: str, ci_pattern: str) -> tuple[Finding, ...]:
    refusals = []
    ci_constraint = f" (out of bound !~{json.dumps(ci_pattern)})"
    for line in stderr.splitlines():
        if not line or line[0].isspace():
            continue
        detail = line.removesuffix(":")
        match = _CUE_FIELD.fullmatch(detail)
        path, message = match.groups() if match else ("", detail)
        if message.endswith(ci_constraint):
            refusals.append(Finding("ci-restatement", path, "This repeats a CI gate."))
        else:
            refusals.append(Finding("cue", path, message))
    return tuple(refusals) or (Finding("cue", "", "CUE validation failed."),)


def _acceptance(blocks: dict[str, JSON]) -> list[tuple[str, JSON]]:
    return [(key, block) for key, block in blocks.items() if _ACCEPTANCE.fullmatch(key)]


def check_close(draft: JSON) -> tuple[Finding, ...]:
    """Check acceptance checkboxes without needing CUE or a variant schema."""
    blocks = cast("dict[str, JSON]", draft["blocks"])
    return tuple(
        Finding(
            "unchecked-acceptance", f"blocks.{key}", "Acceptance boxes are unchecked."
        )
        for key, block in _acceptance(blocks)
        if cast("JSON", block["metrics"])["uncheckedItems"]
    )


def _issue_warnings(
    draft: JSON, kind: str, patterns: dict[str, str]
) -> tuple[Finding, ...]:
    warnings = []
    blocks = cast("dict[str, JSON]", draft["blocks"])
    shape = "task" if kind == "chore" else kind
    if shape in {"epic", "feature", "task", "defect"}:
        title = cast("str", blocks["title"]["visible"])
        matches = bool(re.search(patterns[shape], title))
        if matches == (shape == "epic"):
            warnings.append(
                Finding(
                    f"{shape}-title", "blocks.title.visible", "Review the title shape."
                )
            )
    for key, block in _acceptance(blocks):
        for index, content in enumerate(cast("list[JSON]", block["content"])):
            for number, item in enumerate(cast("list[JSON]", content.get("items", []))):
                if _JOINED_CHECKS.search(cast("str", item["visible"])):
                    path = f"blocks.{key}.content.{index}.items.{number}.visible"
                    warnings.append(
                        Finding(
                            "joined-checks",
                            path,
                            "This may join two checks with 'and'.",
                        )
                    )
    return tuple(warnings)


def _variant_files(schema: Path | None) -> list[str]:
    if schema is None:
        return []
    sections = schema.with_name("issue-sections.cue")
    if not sections.is_file():
        sections = SCHEMAS / sections.name
    return [str(sections.resolve()), str(schema.resolve())]


def _check_issue(
    draft: JSON, parent_type: str | None, rules: dict[str, str]
) -> CheckResult:
    if draft["object"] != "issue":
        return CheckResult()
    kind = cast("str", draft["variant"]).casefold()
    expected = _PARENT_TYPES.get(kind)
    refusals = ()
    if kind == "feature" and parent_type is None:
        expected = None
    if expected and (parent_type or "").casefold() != expected.casefold():
        refusals = (
            Finding("parent-type", "metadata.parent", f"Parent must be an {expected}."),
        )
    return CheckResult(refusals, _issue_warnings(draft, kind, rules))


def _unfit_variant(
    metadata: JSON, variant: str, variant_schema: Path | None
) -> Finding | None:
    kind = variant.casefold()
    if metadata.get("status") == "Unverified" and kind != "defect":
        return Finding(
            "unverified-type", "metadata.status", "Only a Defect can be Unverified."
        )
    if variant_schema is None and kind not in WORK_VARIANTS:
        return Finding(
            "issue-schema", "variant", f"No issue schema supplied for {variant}."
        )
    return None


def check(
    draft: JSON,
    schemas: Path,
    *,
    variant_schema: Path | None = None,
    definition: str = "#Draft",
    parent_type: str | None = None,
) -> CheckResult:
    """Vet a normalized draft against the shared files and its type schema.

    Issue drafts with metadata use the shipped work schema. Supply a trusted
    variant file for service drafts. An explicit definition can constrain
    other kinds of content. The caller looks up the actual parent issue type.
    """
    metadata = draft.get("metadata")
    variant = draft.get("variant")
    if (
        draft.get("object") == "issue"
        and isinstance(metadata, dict)
        and (metadata or variant_schema is not None)
        and isinstance(variant, str)
        and definition in {"#Draft", "#Variant"}
    ):
        kind = variant.casefold()
        if finding := _unfit_variant(metadata, variant, variant_schema):
            return CheckResult((finding,))
        variant_schema = variant_schema or SCHEMAS / f"issue.{kind}.cue"
        fields = metadata.get("fields")
        if isinstance(fields, dict) and fields.get("source") == "review":
            metadata = {**metadata, "fields": {**fields, "source": "Review"}}
        draft = {**draft, "variant": kind, "metadata": metadata}
        definition = "#TypedIssue & #Variant"

    binary = cue_runtime.resolve()
    shared = [
        str((schemas / name).resolve())
        for name in ("core.cue", "issue.cue", "taxonomy.cue")
    ]
    vet = _cue(
        binary,
        "vet",
        "--all-errors",
        "-c",
        "-d",
        f"#Draft & ({definition})",
        *shared,
        *_variant_files(variant_schema),
        "json:",
        "-",
        data=json.dumps(draft),
    )
    if error := _process_error(vet, binary):
        return error
    patterns = _cue(binary, "export", *shared, "-e", _PATTERNS, "--out", "json")
    if error := _process_error(patterns, binary):
        return error
    if not patterns.ok:
        stderr = (vet.stderr or patterns.stderr).decode("utf-8", errors="replace")
        return CheckResult(_cue_refusals(stderr, ""))
    rules = cast("dict[str, str]", json.loads(patterns.stdout.decode("utf-8")))
    if not vet.ok:
        return CheckResult(
            _cue_refusals(vet.stderr.decode("utf-8", errors="replace"), rules["ci"])
        )
    return _check_issue(draft, parent_type, rules)


def section(finding: Finding) -> str:
    """Name the draft section a finding points at."""
    top, _, rest = finding.path.partition(".")
    return rest.partition(".")[0] if top == "blocks" else top or "draft"


# Retained values that change a body rule: (kind, value) -> CUE literal.
_BOUND: dict[tuple[str, object], str] = {
    ("change", "Irreversible"): '"Irreversible"',
    ("problem", "Recurring"): '"Recurring"',
    ("problem", "One-off"): '"One-off"',
}


def _retained(metadata: JSON | None, kind: str) -> tuple[str, object] | None:
    """The metadata field a body-only check must keep, as (name, value)."""
    name = {"change": "reversibility", "problem": "recurrence"}.get(kind)
    fields = metadata.get("fields") if isinstance(metadata, dict) else None
    if name is None or not isinstance(fields, dict):
        return None
    return (name, fields.get(name))


def lint(
    body: str,
    kind: str,
    schemas: Path = SCHEMAS,
    *,
    metadata: JSON | None = None,
    check_metadata: bool = True,
) -> CheckResult:
    """Check a rendered issue body and optional metadata against its type's schema.

    Metadata gets the full type check. Without it, or with `check_metadata`
    off, only the title, sections and size limits are checked; the metadata
    still tells a Change's rollback rule whether the change is reversible. The
    parent's type is not known here, so that rule is left to the writer. Nothing
    outside the inputs and the schema files is read.
    """
    try:
        draft = normalize(
            body.lstrip("\n"), object="issue", variant=kind, metadata=metadata or {}
        )
    except (Refused, ValueError) as exc:
        return CheckResult((Finding("draft", "", str(exc)),))
    if metadata and check_metadata:
        result = check(draft, schemas)
    else:
        variant = SCHEMAS / f"issue.{kind}.cue"
        body_schema = "_IncidentBody" if kind == "incident" else _BODY
        retained = _retained(metadata, kind)
        if retained and (kind, retained[1]) in _BOUND:
            literal = _BOUND[kind, retained[1]]
            variant_type = f"#Variant & {{metadata: fields: {retained[0]}: {literal}}}"
            body_schema = _BODY.replace("#Variant", f"({variant_type})")
        result = check(draft, schemas, variant_schema=variant, definition=body_schema)
    return CheckResult(
        tuple(f for f in result.refusals if f.code != "parent-type"), result.warnings
    )
