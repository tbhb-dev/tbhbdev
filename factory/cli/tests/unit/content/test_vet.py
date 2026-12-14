import io
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev import cli, cue_runtime, issue_check
from tbhbdev.content import issue_client, vet
from tbhbdev.content.issue.edit import IssueEdit, _patch_sections, edit_issue
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.content.model import Refused, normalize
from tbhbdev.pull_request.frontmatter import parse_frontmatter
lazy from tbhbdev.support.json import JSON

SCHEMAS = Path(__file__).resolve().parents[3] / "schemas"
TESTDATA = Path(__file__).resolve().parents[3] / "src/tbhbdev/pm/schemas/testdata"
CI_HINT = "CI already checks this; state the observable outcome instead"
TITLE = "Analysts can download reports"


def issue(markdown: str, variant: str) -> JSON:
    return normalize(markdown, object="issue", variant=variant, metadata={})


@pytest.fixture
def variant_schema(tmp_path: Path) -> Path:
    variant = tmp_path / "variant.cue"
    variant.write_text(
        """package content
#Fixture: {
    blocks: {
        title: #FeatureTitle
        "acceptance-criteria": #IssueSection & {
            content: [{items: [...#Criterion], ...}]
        }
        verification: #IssueSection & {content: [{items: [...#VerificationItem], ...}]}
        ...
    }
    ...
}
"""
    )
    return variant


class MissingCIRestatementError(AssertionError):
    pass


def miss(criterion: str, reason: str) -> pytest.ParameterSet:
    mark = pytest.mark.xfail(
        strict=True, reason=reason, raises=MissingCIRestatementError
    )
    return pytest.param(criterion, True, marks=mark)


@pytest.mark.parametrize(
    ("criterion", "refused"),
    [
        ("tests pass", True),
        ("CI is green", True),
        ("12/12 pass", True),
        ("tests passed", True),
        ("All tests have passed.", True),
        ("12/12 tests are passing", True),
        miss(
            "12/12 tests have been passing", "Only one numeric auxiliary is accepted."
        ),
        miss("All tests must pass", "The auxiliary list omits the modal must."),
        miss("tests pass!", "The pattern only allows a trailing period."),
        miss("The unit test suite passes", "The pattern allows only one modifier."),
        miss(
            "All unit and integration tests pass", "Coordinated qualifiers are omitted."
        ),
        miss("12/12 checks pass", "The numeric alternative omits the noun checks."),
        ("12/12 passwords hide their characters", False),
        ("The layout shows the name and email", False),
        ("The command reports which tests passed", False),
        ("Users can download a CSV report", False),
        ("CI reports the failing check by name", False),
    ],
)
def test_ci_restatement(criterion: str, refused: bool, variant_schema: Path) -> None:
    for acceptance, verification in (
        (criterion, "Read the report"),
        ("Download the report", criterion),
    ):
        markdown = (
            f"# {TITLE}\n\n## Acceptance criteria\n- [ ] {acceptance}\n\n"
            f"## Verification\n- {verification}\n"
        )
        result = vet.check(
            issue(markdown, "Feature"),
            SCHEMAS,
            variant_schema=variant_schema,
            definition="#Fixture",
            parent_type="Epic",
        )
        if refused:
            if not result.refusals:
                raise MissingCIRestatementError(criterion)
            (finding,) = (
                item for item in result.refusals if item.code == "ci-restatement"
            )
            assert vet.guide(finding) == CI_HINT
            assert vet.format_refusal(finding).endswith(CI_HINT)
        else:
            assert not result.refusals


@pytest.mark.parametrize(
    ("variant", "title", "parent", "refusals", "warnings"),
    [
        ("Epic", TITLE, "Initiative", (), ("epic-title",)),
        ("Feature", "Daily report delivery", "epic", (), ("feature-title",)),
        ("task", "CSV export documentation", None, (), ("task-title",)),
        ("Chore", "Document the export endpoint", None, (), ()),
        ("Defect", "Reports vanish after export", None, (), ("defect-title",)),
        ("Defect", "Reports vanish when filters change", None, (), ()),
        ("Epic", "Daily report delivery", "Task", ("parent-type",), ()),
        ("Feature", TITLE, None, (), ()),
        ("Feature", TITLE, "Feature", ("parent-type",), ()),
        ("Epic", "Daily report delivery", None, ("parent-type",), ()),
        ("Initiative", "Daily report delivery", None, (), ()),
    ],
)
def test_issue_checks(
    variant: str,
    title: str,
    parent: str | None,
    refusals: tuple[str, ...],
    warnings: tuple[str, ...],
) -> None:
    draft = issue(
        f"# {title}\n\n## Acceptance criteria\nExplain the outcome.\n\n"
        "- [ ] The preview opens and the log updates\n- [x] Show the name and email\n",
        variant,
    )
    result = vet.check(draft, SCHEMAS, parent_type=parent)
    assert tuple(item.code for item in result.refusals) == refusals
    assert tuple(item.code for item in result.warnings) == (*warnings, "joined-checks")
    joined_check = result.warnings[-1]
    assert joined_check.path == "blocks.acceptance-criteria.content.1.items.0.visible"


APPROVED_SOURCES = (
    "Operator",
    "Review",
    "Incident",
    "Check",
    "Backport",
    "Triage",
    "Coord",
    "Agent",
    "Design work",
    "Audit",
)


@pytest.mark.parametrize("source", [*APPROVED_SOURCES, "review", "Unknown"])
def test_work_issue_schema(source: str) -> None:
    draft = normalize(
        "# Readers can retry previews\n\n"
        "## Outcome\n\nReaders can reopen previews.\n\n"
        "## Context\n\nReaders need reliable previews.\n\n"
        "## Acceptance criteria\n\n- AC1: Preview responds.\n- AC2: Retry works.\n\n"
        "## Verification\n\n- V1: Preview responds.\n",
        object="issue",
        variant="Feature",
        metadata={
            "type": "Feature",
            "area": "area:reports",
            "fields": {"work-type": "Planned", "source": source},
            "assignees": [],
            "parent": "owner/repo#53",
        },
    )
    result = vet.check(draft, SCHEMAS, parent_type="Epic")
    if source == "Unknown":
        diagnostic = "\n".join(
            vet.format_refusal(item)
            for item in result.refusals
            if item.path == "metadata.fields.source"
        )
        assert all(f'"{value}"' in diagnostic for value in APPROVED_SOURCES), diagnostic
    else:
        assert result == vet.CheckResult()


@pytest.mark.parametrize(
    ("area", "refusal_paths"),
    [(None, ()), ("area:reports", ()), ("area:Reports", ("metadata.area",))],
)
def test_imported_issue_area(area: str | None, refusal_paths: tuple[str, ...]) -> None:
    metadata: JSON = {
        "type": "Feature",
        "fields": {"source": "Operator"},
        "assignees": [],
    }
    if area is not None:
        metadata["area"] = area
    draft = normalize(
        f"# {TITLE}\n\n## Context\n\nExports were requested in the original issue.\n",
        object="issue",
        variant="Imported",
        metadata=metadata,
    )
    result = vet.check(draft, SCHEMAS)
    assert tuple(item.path for item in result.refusals) == refusal_paths


def test_service_issue_schema(tmp_path: Path) -> None:
    draft = normalize(
        "# Reports vanished during export\n",
        object="issue",
        variant="Triage",
        metadata={"type": "Triage", "area": "area:reports", "fields": {}},
    )
    assert vet.check(draft, SCHEMAS).refusals == (
        vet.Finding("issue-schema", "variant", "No issue schema supplied for Triage."),
    )

    variant = tmp_path / "issue.triage.cue"
    variant.write_text("package content\n#Variant: {variant: #Triage, ...}\n")
    variant.with_name("issue-sections.cue").write_text(
        'package content\n#Triage: "triage"\n'
    )
    result = vet.check(draft, SCHEMAS, variant_schema=variant)
    assert result == vet.CheckResult()

    fields: JSON = {}
    draft["metadata"] = {"type": "Triage", "fields": fields}
    result = vet.check(draft, SCHEMAS, variant_schema=variant)
    assert tuple(item.path for item in result.refusals) == ("metadata.area",)


@pytest.mark.parametrize(
    ("name", "fields", "refusal_paths"),
    [
        ("no-work-type", {}, ()),
        ("work-type", {"work-type": "Unplanned"}, ('metadata.fields."work-type"',)),
        ("responder", {}, ()),
        ("responder-misplaced", {}, ("blockOrder.1", "blockOrder.2")),
    ],
)
def test_incident_has_no_work_type(
    name: str, fields: JSON, refusal_paths: tuple[str, ...]
) -> None:
    path = (
        TESTDATA / "incident" / f"{name}.{'invalid' if refusal_paths else 'valid'}.md"
    )
    metadata, body = parse_frontmatter(path.read_text(encoding="utf-8"))
    assert cast("JSON", metadata)["fields"] == fields
    result = vet.lint(body, "incident", metadata=cast("JSON", metadata))
    assert tuple(item.path for item in result.refusals) == refusal_paths


@pytest.mark.parametrize(
    ("name", "refusal_paths"),
    [
        ("responder", ()),
        ("no-work-type", ()),
        ("responder-misplaced", ("blockOrder.1", "blockOrder.2")),
    ],
)
def test_incident_body_order_without_metadata(
    name: str, refusal_paths: tuple[str, ...]
) -> None:
    path = (
        TESTDATA / "incident" / f"{name}.{'invalid' if refusal_paths else 'valid'}.md"
    )
    _, body = parse_frontmatter(path.read_text(encoding="utf-8"))
    result = vet.lint(body, "incident")
    assert tuple(item.path for item in result.refusals) == refusal_paths


@pytest.mark.parametrize(
    ("kind", "title", "refused"),
    [
        ("Initiative", "Reports reach customers daily", False),
        ("Epic", "Daily report delivery", False),
        ("Feature", TITLE, False),
        ("Task", "Document the export endpoint", False),
        ("Chore", "Update the export dependencies", False),
        ("Defect", "Reports vanish when filters change", False),
        ("Spike", "Can reports arrive by email?", False),
        ("Feature", "Feature enables report delivery", True),
        ("Task", "[Export] Document the endpoint", True),
        ("Defect", "Reports vanish after export.", True),
        ("Spike", "Check whether reports arrive by email", True),
    ],
)
def test_title_definitions(kind: str, title: str, refused: bool) -> None:
    draft = issue(f"# {title}\n", "Fixture")
    definition = f"{{blocks: {{title: #{kind}Title, ...}}, ...}}"
    result = vet.check(draft, SCHEMAS, definition=definition)
    assert bool(result.refusals) == refused
    assert all(item.path.startswith("blocks.title.") for item in result.refusals)


@pytest.mark.parametrize(
    ("area", "refused"),
    [
        ("area:cli", False),
        ("area:factory/cli", False),
        ("area:Factory/cli", True),
        ("area:/cli", True),
        ("area:factory//cli", True),
        ("area:factory/", True),
    ],
)
def test_area_label(area: str, refused: bool) -> None:
    draft = normalize(
        f"# {TITLE}\n", object="issue", variant="Fixture", metadata={"area": area}
    )
    result = vet.check(
        draft, SCHEMAS, definition="{metadata: {area: #AreaLabel, ...}, ...}"
    )
    assert tuple(item.path for item in result.refusals) == (
        ("metadata.area",) if refused else ()
    )


def test_vet_reports_multiple_fields() -> None:
    result = vet.check({"schemaVersion": 1}, SCHEMAS)
    fields = "blockOrder blocks inline metadata metrics object variant"
    assert {item.path for item in result.refusals} == set(fields.split())
    assert vet.format_refusal(result.refusals[0]) == (
        "blockOrder: field is required but not present\n"
        "Revise the value to meet the schema constraint."
    )


def test_vet_reports_invalid_schema(tmp_path: Path) -> None:
    (finding,) = vet.check({}, SCHEMAS, definition="#Unknown").refusals
    assert finding == vet.Finding("cue", "", 'reference "#Unknown" not found')
    assert "no such file" in vet.check({}, tmp_path).refusals[0].message


def test_non_issue() -> None:
    draft = normalize(
        "A comment", object="issue-comment", variant="Feature", metadata={}
    )
    assert vet.check(draft, SCHEMAS) == vet.CheckResult()


def test_vet_fails_without_a_diagnostic(mocker: MockerFixture) -> None:
    def fail(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(argv, 1, stdout=b"", stderr=b"")

    mocker.patch.object(
        cue_runtime, "resolve", autospec=True, return_value=Path("/unused")
    )
    mocker.patch.object(subprocess, "run", autospec=True, side_effect=fail)
    (finding,) = vet.check({}, SCHEMAS).refusals
    assert vet.format_refusal(finding).startswith("CUE validation failed.\n")


@pytest.mark.parametrize("subcommand", ["vet", "export"])
def test_vet_reports_timeout(mocker: MockerFixture, subcommand: str) -> None:
    def slow(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if argv[1] == subcommand:
            raise subprocess.TimeoutExpired(argv, 30)
        return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")

    mocker.patch.object(
        cue_runtime, "resolve", autospec=True, return_value=Path("/unused")
    )
    mocker.patch.object(subprocess, "run", autospec=True, side_effect=slow)
    (finding,) = vet.check({}, SCHEMAS).refusals
    assert finding == vet.Finding("cue", "", "CUE validation timed out.")


def test_vet_reports_missing_binary(mocker: MockerFixture) -> None:
    def missing(
        *_args: object, **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        raise FileNotFoundError

    mocker.patch.object(
        cue_runtime, "resolve", autospec=True, return_value=Path("/unused")
    )
    mocker.patch.object(subprocess, "run", autospec=True, side_effect=missing)
    (finding,) = vet.check({}, SCHEMAS).refusals
    assert finding == vet.Finding("cue", "", "/unused is not installed.")


def test_vet_requires_pinned_binary(mocker: MockerFixture) -> None:
    def missing() -> Path:
        message = "cue 0.18.0 is not installed"
        raise cue_runtime.CUEError(message)

    mocker.patch.object(cue_runtime, "resolve", autospec=True, side_effect=missing)
    with pytest.raises(cue_runtime.CUEError, match="is not installed"):
        vet.check({}, SCHEMAS)


@pytest.mark.parametrize("kind", sorted(vet.WORK_VARIANTS))
def test_lint_draft_per_type(kind: str) -> None:
    valid_meta, valid_body = parse_frontmatter(
        (TESTDATA / kind / "blocked-by.valid.md").read_text(encoding="utf-8")
    )
    assert vet.lint(valid_body, kind, metadata=cast("JSON", valid_meta)).refusals == ()
    invalid_meta, invalid_body = parse_frontmatter(
        (TESTDATA / kind / "depends-on.invalid.md").read_text(encoding="utf-8")
    )
    (finding, *rest) = vet.lint(
        invalid_body, kind, metadata=cast("JSON", invalid_meta)
    ).refusals
    assert (finding.code, finding.path, rest) == ("cue", "metadata.depends_on", [])
    assert vet.section(finding) == "metadata"


def test_a_posted_plan_body_passes_the_live_check_with_or_without_its_heading() -> None:
    text = (TESTDATA / "plan" / "blocked-by.valid.md").read_text(encoding="utf-8")
    _, body = parse_frontmatter(text)
    title = "Sequence the report rollout"
    unheaded = text.replace(f"# {title}\n\n", "")
    for posted in (text, unheaded, body, body.split("\n", 2)[2]):
        result = issue_check.lint_draft(posted, "plan", SCHEMAS, title=title)
        assert result.refusals == ()


def test_a_retitled_plan_passes_the_live_check_without_its_old_heading() -> None:
    text = (TESTDATA / "plan" / "blocked-by.valid.md").read_text(encoding="utf-8")
    _, body = parse_frontmatter(text)
    result = issue_check.lint_draft(
        body, "plan", SCHEMAS, title="Sequence the revised report rollout"
    )
    assert result.refusals == ()


def test_a_plan_with_only_relates_to_frontmatter_passes_the_live_check() -> None:
    text = (TESTDATA / "plan" / "blocked-by.valid.md").read_text(encoding="utf-8")
    _, body = parse_frontmatter(text)
    posted = f"---\nrelates_to:\n  - owner/repo#12\n---\n\n{body}"
    title = "Sequence the report rollout"
    assert issue_check.lint_draft(posted, "plan", SCHEMAS, title=title).refusals != ()
    live = issue_check.lint_draft(
        posted, "plan", SCHEMAS, title=title, check_metadata=False
    )
    assert live.refusals == ()


def test_a_filed_irreversible_change_passes_the_live_check_without_rollback() -> None:
    text = (TESTDATA / "change" / "irreversible.valid.md").read_text(encoding="utf-8")
    title = "Rotate the edge certificate on the proxy"
    for posted in (text, text.replace("\n", "\r\n")):
        result = issue_check.lint_draft(
            posted, "change", SCHEMAS, title=title, check_metadata=False
        )
        assert [(f.path, f.message) for f in result.refusals] == []


@pytest.mark.parametrize(
    ("field", "valid", "invalid"),
    [
        ("authority", "Operator", "Unknown"),
        ("reversibility", "Irreversible", '["Reversible"]'),
    ],
)
def test_change_metadata_rejects_invalid_fields(
    field: str, valid: str, invalid: str
) -> None:
    text = (TESTDATA / "change" / "irreversible.valid.md").read_text(encoding="utf-8")
    result = issue_check.lint_draft(
        text.replace(f"{field}: {valid}", f"{field}: {invalid}"), "change", SCHEMAS
    )
    assert f"metadata.fields.{field}" in [f.path for f in result.refusals]


@pytest.mark.parametrize(
    ("field", "valid", "invalid"),
    [
        ("severity", "SEV3", "SEV9"),
        ("recurrence", "Recurring", '["Recurring"]'),
    ],
)
def test_problem_metadata_rejects_invalid_fields(
    field: str, valid: str, invalid: str
) -> None:
    text = (TESTDATA / "problem" / "recurring.valid.md").read_text(encoding="utf-8")
    assert issue_check.lint_draft(text, "problem", SCHEMAS).refusals == ()
    result = issue_check.lint_draft(
        text.replace(f"{field}: {valid}", f"{field}: {invalid}"), "problem", SCHEMAS
    )
    assert f"metadata.fields.{field}" in [f.path for f in result.refusals]


@pytest.mark.parametrize(
    ("fixture", "recurrence", "message"),
    [
        ("recurrence-missing.invalid", "Recurring", "field is required"),
        ("recurring.valid", "One-off", "Omit the Recurrence section"),
        ("recurrence-missing.invalid", "Often", ""),
        ("recurrence-missing.invalid", None, ""),
    ],
)
def test_live_recurrence(fixture: str, recurrence: str | None, message: str) -> None:
    text = (TESTDATA / "problem" / f"{fixture}.md").read_text(encoding="utf-8")
    if recurrence is None:
        _, text = parse_frontmatter(text)
    else:
        text = text.replace("recurrence: Recurring", f"recurrence: {recurrence}")
    result = issue_check.lint_draft(text, "problem", SCHEMAS, check_metadata=False)
    assert bool(result.refusals) == bool(message)
    assert message in " ".join(f.message for f in result.refusals)


@pytest.mark.parametrize(
    ("kind", "fixtures", "reported"),
    [
        ("change", ("blocked-by.valid", "missing-rollback.invalid"), "rollback"),
        ("problem", ("recurring.valid", "recurrence-missing.invalid"), "recurrence"),
        ("decision", ("options.valid", "authority-missing.invalid"), "operator"),
        ("decision", ("options.valid", "options-one.invalid"), "options"),
    ],
)
def test_lint_stdin_checks_the_type_metadata(
    kind: str,
    fixtures: tuple[str, str],
    reported: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def lint_stdin(fixture: str) -> tuple[int, list[str]]:
        text = (TESTDATA / kind / f"{fixture}.md").read_text(encoding="utf-8")
        monkeypatch.setattr(sys, "stdin", io.StringIO(text))
        code = cli.main(["issue", "lint", "-", "--type", kind])
        return code, capsys.readouterr().out.splitlines()

    valid, invalid = fixtures
    code, lines = lint_stdin(valid)
    assert (code, lines[-1]) == (0, "0 errors, 0 warnings.")

    code, lines = lint_stdin(invalid)
    errors = [line for line in lines if line.startswith("error ")]
    assert code == 1
    assert any(reported in line.casefold() for line in errors), lines


def test_a_retitled_chore_fails_on_its_title_not_its_retained_heading() -> None:
    posted = "# Retire the legacy report exporter\n\nRemove the exporter."
    result = issue_check.lint_draft(posted, "chore", SCHEMAS, title="Retire it")
    assert any(f.code == "cue" and "title" in f.path for f in result.refusals)


def lint_valid(kind: str, drop: str | None = None, **change: str) -> list[str]:
    parsed, body = parse_frontmatter(
        (TESTDATA / kind / "blocked-by.valid.md").read_text(encoding="utf-8")
    )
    meta = {**cast("dict[str, object]", parsed), **change}
    if drop is not None:
        del meta[drop]
    result = vet.lint(body, kind, metadata=cast("JSON", meta))
    return [f.path for f in result.refusals]


def test_lint_feature_parent_is_optional_with_the_shipped_schema() -> None:
    assert lint_valid("feature", drop="parent") == []
    assert lint_valid("feature") == []
    assert lint_valid("feature", parent="not a ref") == ["metadata.parent"]


def test_lint_epic_still_requires_a_parent() -> None:
    assert lint_valid("epic", drop="parent") == ["metadata.parent"]


def test_lint_without_metadata_checks_the_body() -> None:
    text = "# Analysts can download reports\n\n## Outcome\n\nToo short.\n"
    result = vet.lint(text, "feature")
    assert {vet.section(f) for f in result.refusals} >= {"outcome"}
    assert vet.lint("no title", "feature").refusals == (
        vet.Finding(
            "draft", "", "Markdown must start with a nonempty level-one ATX heading"
        ),
    )


INTAKE = (
    "# Previews freeze when the report opens\n\n"
    "## Outcome\n\nThe preview stays responsive when the report opens.\n\n"
    "{actual}{reproduction}"
    "## Acceptance criteria\n\n- AC1: The preview responds when the report opens.\n\n"
    "## Verification\n\n- V1: {check}\n"
)
STEPS = "## Reproduction\n\n1. Open the monthly report.\n\n"
ACTUAL = "## Actual\n\nThe preview stops responding.\n\n"
OPEN_CHECK = "Open the report and confirm the preview responds."
REGRESSION = "Regression test: Check that the report preview responds."


def defect(status: str, *, reproduction: str, check: str, actual: str = ACTUAL) -> JSON:
    return normalize(
        INTAKE.format(actual=actual, reproduction=reproduction, check=check),
        object="issue",
        variant="Defect",
        metadata={
            "type": "Defect",
            "area": "area:reports",
            "fields": {"work-type": "Unplanned", "severity": "SEV2"},
            "status": status,
            "assignees": [],
        },
    )


def test_unverified_defect_needs_no_reproduction() -> None:
    draft = defect("Unverified", reproduction="", check=OPEN_CHECK)
    assert vet.check(draft, SCHEMAS) == vet.CheckResult()


def test_unverified_defect_still_needs_the_failure() -> None:
    draft = defect("Unverified", reproduction="", check=OPEN_CHECK, actual="")
    result = vet.check(draft, SCHEMAS)
    assert any(item.path.startswith("blocks.actual") for item in result.refusals)


@pytest.mark.parametrize(
    ("reproduction", "check", "path"),
    [
        ("", REGRESSION, "blocks.reproduction"),
        (STEPS, OPEN_CHECK, "blocks.verification"),
    ],
)
def test_ready_defect_needs_steps_and_a_regression_test(
    reproduction: str, check: str, path: str
) -> None:
    draft = defect("Ready", reproduction=reproduction, check=check)
    result = vet.check(draft, SCHEMAS)
    assert any(item.path.startswith(path) for item in result.refusals)


def test_ready_defect_with_steps_and_a_regression_test() -> None:
    draft = defect("Ready", reproduction=STEPS, check=REGRESSION)
    assert vet.check(draft, SCHEMAS) == vet.CheckResult()


@pytest.mark.parametrize("status", ["Draft", "Ready"])
def test_verified_defect_without_reproduction_is_refused(status: str) -> None:
    draft = defect(status, reproduction="", check=REGRESSION)
    result = vet.check(draft, SCHEMAS)
    assert any(item.path.startswith("blocks.reproduction") for item in result.refusals)
    draft = defect(status, reproduction=STEPS, check=REGRESSION)
    assert vet.check(draft, SCHEMAS) == vet.CheckResult()


def test_non_defect_cannot_be_unverified() -> None:
    draft = normalize(
        f"# {TITLE}\n",
        object="issue",
        variant="Feature",
        metadata={"type": "Feature", "status": "Unverified"},
    )
    result = vet.check(draft, SCHEMAS, parent_type="Epic")
    assert result.refusals == (
        vet.Finding(
            "unverified-type", "metadata.status", "Only a Defect can be Unverified."
        ),
    )
    assert vet.guide(result.refusals[0]).startswith("Use Draft")


def test_patch_sections_removes_empty_sections() -> None:
    prose = (
        "## Outcome\n\nDone.\n\n"
        "## Acceptance criteria\n\n- Criteria one.\n\n"
        "## Verification\n\n- Run test.\n"
    )
    assert _patch_sections(prose, {"Acceptance criteria": ""}) == (
        "## Outcome\n\nDone.\n\n## Verification\n\n- Run test.\n"
    )
    assert (
        _patch_sections(prose, {"Outcome": "   ", "Verification": "", "Missing": ""})
        == "## Acceptance criteria\n\n- Criteria one.\n"
    )


@pytest.mark.usefixtures("private_issue_scans")
def test_edit_issue_retype_epic_to_chore_removes_forbidden_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    ref = IssueRef("example", "demo", 7)
    epic: JSON = {
        "number": 7,
        "title": "Update build configuration",
        "type": {"name": "Epic"},
        "labels": [{"name": "area:cli"}],
        "assignees": [],
        "version": 1,
        "body": (
            "## Outcome\n\n"
            "Build configuration stays current across targets.\n\n"
            "## Context\n\n"
            "Retype check.\n\n"
            "## Acceptance criteria\n\n"
            "- Configuration builds cleanly.\n\n"
            "## Verification\n\n"
            "- V1: Run `bazelisk test //factory/cli/...` and confirm it passes.\n"
        ),
    }

    class _Client:
        def rest(self, method: str, path: str, payload: JSON | None = None) -> JSON:
            assert method == "GET"
            assert payload is None
            if path == "/repos/example/demo":
                return {"full_name": "example/demo", "visibility": "private"}
            return epic

        def graphql(self, *_a: object, **_kw: object) -> JSON:
            return {}

    client = _Client()
    with pytest.raises(Refused, match="acceptance-criteria"):
        edit_issue(ref, IssueEdit(issue_type="Chore"), client=client, dry_run=True)

    dry = edit_issue(
        ref,
        IssueEdit(issue_type="Chore", sections={"Acceptance criteria": ""}),
        client=client,
        dry_run=True,
    )
    assert dry["changed_keys"] == ["body", "type"]
    payload = cast("JSON", dry["payload"])
    assert "## Acceptance criteria" not in str(payload["body"])


class _EditIssueClient:
    def __init__(self, issue_data: JSON) -> None:
        self.patched = False
        self.issue = issue_data
        self.mutations: list[JSON] = []

    def rest(self, method: str, path: str, payload: JSON | None = None) -> JSON:
        if method == "GET":
            if path == "/repos/example/demo":
                return {"full_name": "example/demo", "visibility": "private"}
            return dict(self.issue)
        assert method == "PATCH"
        assert payload is not None
        self.patched = True
        self.issue.update(payload)
        if isinstance(version := self.issue.get("version"), int):
            self.issue["version"] = version + 1
        return dict(self.issue)

    def graphql(self, query: str, variables: JSON) -> JSON:
        if "issueFields(" in query:
            opts = [
                {"id": "O_PLANNED", "name": "Planned"},
                {"id": "O_UNPLANNED", "name": "Unplanned"},
            ]
            wt = {
                "id": "F_WORK",
                "name": "Work type",
                "dataType": "SINGLE_SELECT",
                "visibility": "RESTRICTED",
                "options": opts,
            }
            return {"data": {"organization": {"issueFields": {"nodes": [wt]}}}}
        if "setIssueFieldValue(" in query:
            self.mutations.append(variables)
            iid = variables["issue"]
            return {"data": {"setIssueFieldValue": {"issue": {"id": iid}}}}
        return {}


def _legacy_defect() -> JSON:
    return {
        "number": 12,
        "node_id": "ISSUE_12",
        "title": "Legacy defect",
        "type": {"name": "Defect"},
        "body": (
            "## Outcome\n\nOld.\n\n"
            '```json tbhbdev-record\n{"version": 1, '
            '"values": {"Severity": "SEV2", "Priority": "P1"}}\n```\n'
        ),
        "version": 1,
    }


@pytest.mark.usefixtures("private_issue_scans")
def test_edit_issue_field_only_skips_prose_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    ref = IssueRef("example", "demo", 7)
    client = _EditIssueClient(_legacy_defect())
    vale = mocker.patch.object(
        issue_client,
        "vale_errors",
        autospec=True,
        return_value=[(1, "project.Rule: Avoid it.")],
    )
    dry = edit_issue(
        ref, IssueEdit(fields={"Work type": "Planned"}), client=client, dry_run=True
    )
    assert dry["changed_keys"] == ["org_fields"]
    assert dry["payload"] == {}
    vale.assert_not_called()

    res = edit_issue(ref, IssueEdit(fields={"Work type": "Planned"}), client=client)
    assert res["changed_keys"] == ["org_fields"]
    assert not client.patched
    assert len(client.mutations) == 1
    vale.assert_not_called()

    cleared = edit_issue(
        ref, IssueEdit(clear_fields=("Severity",)), client=client, dry_run=True
    )
    assert cleared["changed_keys"] == ["body"]
    vale.assert_not_called()

    vale.side_effect = FileNotFoundError
    outside_repo = edit_issue(
        ref, IssueEdit(fields={"Work type": "Unplanned"}), client=client, dry_run=True
    )
    assert outside_repo["changed_keys"] == ["org_fields"]
    vale.assert_not_called()


@pytest.mark.usefixtures("private_issue_scans")
def test_edit_issue_body_edit_runs_prose_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    ref = IssueRef("example", "demo", 7)
    client = _EditIssueClient(_legacy_defect())
    vale = mocker.patch.object(
        issue_client,
        "vale_errors",
        autospec=True,
        return_value=[(1, "project.Rule: Avoid it.")],
    )
    with pytest.raises(Refused, match=r"\nline 1: vale project\.Rule: Avoid it\."):
        edit_issue(
            ref,
            IssueEdit(sections={"Outcome": "Bad; prose."}),
            client=client,
            dry_run=True,
        )
    assert vale.call_count == 1
    assert not client.patched

    with pytest.raises(Refused, match=r"\nline 1: vale project\.Rule: Avoid it\."):
        edit_issue(
            ref,
            IssueEdit(
                sections={"Outcome": "Bad; prose."}, fields={"Work type": "Planned"}
            ),
            client=client,
        )
    assert not client.patched
    assert not client.mutations


def test_change_body_requires_change_rollback_and_approver() -> None:
    sections = {
        "change": (
            "## Change\n\nInstall the new certificate and reload the proxy service."
        ),
        "rollback": (
            "## Rollback\n\nRestore the previous certificate and reload the proxy."
        ),
        "approver": "## Approver\n\nThe operations lead approved this rotation.",
    }
    title = "# Rotate the edge certificate on the proxy\n\n"
    full = title + "\n\n".join(sections.values()) + "\n"
    assert vet.lint(full, "change").refusals == ()
    for missing in sections:
        partial = title + "\n\n".join(
            text for key, text in sections.items() if key != missing
        )
        refusals = vet.lint(f"{partial}\n", "change").refusals
        assert any(item.path.startswith(f"blocks.{missing}") for item in refusals), (
            refusals
        )


def test_patch_sections_clears_preamble() -> None:
    prose = (
        "# Heading\n\n"
        "Intro text.\n\n"
        "```\n## Not a heading\n```\n\n"
        "## Outcome\n\nDone.\n"
    )
    assert _patch_sections(prose, {}, clear_preamble=True) == "## Outcome\n\nDone.\n"
    assert _patch_sections(prose, {"Outcome": "New."}, clear_preamble=True) == (
        "## Outcome\n\nNew.\n"
    )
    assert _patch_sections("# Heading only\n", {}, clear_preamble=True) == ""
    no_preamble = "## Outcome\n\nDone."
    assert _patch_sections(no_preamble, {}, clear_preamble=True) == no_preamble


@pytest.mark.usefixtures("private_issue_scans")
def test_edit_issue_clear_preamble_passes_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    ref = IssueRef("example", "demo", 7)
    prose = (
        "# Extra heading\n\n"
        "## Outcome\n\n"
        "Build configuration stays current across targets.\n\n"
        "## Verification\n\n"
        "- V1: Run `bazelisk test //factory/cli/...` and confirm it passes.\n"
    )
    chore: JSON = {
        "number": 7,
        "title": "Update build configuration",
        "type": {"name": "Chore"},
        "labels": [{"name": "area:cli"}],
        "assignees": [],
        "version": 1,
        "body": (
            f"{prose}\n"
            '```json tbhbdev-record\n{"version": 1, '
            '"values": {"Priority": "P1"}}\n```\n'
        ),
    }
    before = vet.lint(f"# {chore['title']}\n\n{chore['body']}", "chore")
    assert [(vet.section(r), r.message) for r in before.refusals] == [
        ("preamble", "field not allowed")
    ]

    client = _EditIssueClient(chore)
    res = edit_issue(ref, IssueEdit(clear_preamble=True), client=client)
    assert res["changed_keys"] == ["body"]
    assert client.patched
    assert "# Extra heading" not in str(client.issue["body"])
    assert '"Priority": "P1"' in str(client.issue["body"])

    after = vet.lint(f"# {chore['title']}\n\n{client.issue['body']}", "chore")
    assert after.refusals == ()
    assert (
        edit_issue(ref, IssueEdit(clear_preamble=True), client=client)["changed_keys"]
        == []
    )

    plain_client = _EditIssueClient({**chore, "body": prose})
    plain_res = edit_issue(ref, IssueEdit(clear_preamble=True), client=plain_client)
    assert plain_res["changed_keys"] == ["body"]
    assert "# Extra heading" not in str(plain_client.issue["body"])
    assert plain_client.issue["body"] == prose.removeprefix("# Extra heading\n\n")


def test_lint_ignores_trailing_issue_record_comments() -> None:
    feature_body = (
        f"# {TITLE}\n\n"
        "## Outcome\n\nReaders can download CSV reports.\n\n"
        "## Context\n\nReports need CSV export.\n\n"
        "## Acceptance criteria\n\n"
        "- AC1: Report downloads as CSV.\n"
        "- AC2: Columns match the preview.\n\n"
        "## Verification\n\n- V1: Download a report and inspect the CSV.\n"
    )
    defect_body = INTAKE.format(actual=ACTUAL, reproduction=STEPS, check=REGRESSION)
    record_comments = (
        "\n\n<!-- tbhbdev-issue-id:01a271b3-eea7-742b-ba52-d28354bb4e8f -->\n\n"
        "<!-- tbhbdev-issue:bd0d278ab21651a50e2a7ee87da4de8d -->"
    )
    assert vet.lint(feature_body + record_comments, "feature").refusals == ()
    assert vet.lint(defect_body + record_comments, "defect").refusals == ()

    record_fence = (
        "\n\n```json tbhbdev-record\n"
        '{"version": 1, "values": {"Severity": "SEV2"}}\n'
        "```\n"
    )
    assert (
        vet.lint(defect_body + record_comments + record_fence, "defect").refusals == ()
    )

    non_record = vet.lint(f"{defect_body}\n\n<!-- hidden -->\n", "defect")
    assert non_record.refusals
    assert any(f.path.startswith("blocks.verification") for f in non_record.refusals)
