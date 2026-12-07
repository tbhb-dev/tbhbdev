import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest

from tbhbdev import content_vet, cue_runtime
from tbhbdev.content import issue_link_checks as checks
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.content_model import Json, Refused, normalize
from tbhbdev.pull_request.frontmatter import parse_frontmatter

SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
TESTDATA = Path(__file__).resolve().parents[2] / "src/tbhbdev/pm/schemas/testdata"
CI_HINT = "CI already checks this; state the observable outcome instead"
TITLE = "Analysts can download reports"


def issue(markdown: str, variant: str) -> content_vet.Json:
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
        result = content_vet.check(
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
            assert content_vet.guide(finding) == CI_HINT
            assert content_vet.format_refusal(finding).endswith(CI_HINT)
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
    result = content_vet.check(draft, SCHEMAS, parent_type=parent)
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
    result = content_vet.check(draft, SCHEMAS, parent_type="Epic")
    if source == "Unknown":
        diagnostic = "\n".join(
            content_vet.format_refusal(item)
            for item in result.refusals
            if item.path == "metadata.fields.source"
        )
        assert all(f'"{value}"' in diagnostic for value in APPROVED_SOURCES), diagnostic
    else:
        assert result == content_vet.CheckResult()


@pytest.mark.parametrize(
    ("area", "refusal_paths"),
    [(None, ()), ("area:reports", ()), ("area:Reports", ("metadata.area",))],
)
def test_imported_issue_area(area: str | None, refusal_paths: tuple[str, ...]) -> None:
    metadata: content_vet.Json = {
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
    result = content_vet.check(draft, SCHEMAS)
    assert tuple(item.path for item in result.refusals) == refusal_paths


def test_service_issue_schema(tmp_path: Path) -> None:
    draft = normalize(
        "# Reports vanished during export\n",
        object="issue",
        variant="Triage",
        metadata={"type": "Triage", "area": "area:reports", "fields": {}},
    )
    assert content_vet.check(draft, SCHEMAS).refusals == (
        content_vet.Finding(
            "issue-schema", "variant", "No issue schema supplied for Triage."
        ),
    )

    variant = tmp_path / "issue.triage.cue"
    variant.write_text("package content\n#Variant: {variant: #Triage, ...}\n")
    variant.with_name("issue-sections.cue").write_text(
        'package content\n#Triage: "triage"\n'
    )
    result = content_vet.check(draft, SCHEMAS, variant_schema=variant)
    assert result == content_vet.CheckResult()

    fields: content_vet.Json = {}
    draft["metadata"] = {"type": "Triage", "fields": fields}
    result = content_vet.check(draft, SCHEMAS, variant_schema=variant)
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
    name: str, fields: content_vet.Json, refusal_paths: tuple[str, ...]
) -> None:
    path = (
        TESTDATA / "incident" / f"{name}.{'invalid' if refusal_paths else 'valid'}.md"
    )
    metadata, body = parse_frontmatter(path.read_text(encoding="utf-8"))
    assert cast("content_vet.Json", metadata)["fields"] == fields
    result = content_vet.lint(
        body, "incident", metadata=cast("content_vet.Json", metadata)
    )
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
    result = content_vet.lint(body, "incident")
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
    result = content_vet.check(draft, SCHEMAS, definition=definition)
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
    result = content_vet.check(
        draft, SCHEMAS, definition="{metadata: {area: #AreaLabel, ...}, ...}"
    )
    assert tuple(item.path for item in result.refusals) == (
        ("metadata.area",) if refused else ()
    )


def test_vet_reports_multiple_fields() -> None:
    result = content_vet.check({"schemaVersion": 1}, SCHEMAS)
    fields = "blockOrder blocks inline metadata metrics object variant"
    assert {item.path for item in result.refusals} == set(fields.split())
    assert content_vet.format_refusal(result.refusals[0]) == (
        "blockOrder: field is required but not present\n"
        "Revise the value to meet the schema constraint."
    )


def test_vet_reports_invalid_schema(tmp_path: Path) -> None:
    (finding,) = content_vet.check({}, SCHEMAS, definition="#Unknown").refusals
    assert finding == content_vet.Finding("cue", "", 'reference "#Unknown" not found')
    assert "no such file" in content_vet.check({}, tmp_path).refusals[0].message


def test_non_issue() -> None:
    draft = normalize(
        "A comment", object="issue-comment", variant="Feature", metadata={}
    )
    assert content_vet.check(draft, SCHEMAS) == content_vet.CheckResult()


def test_vet_fails_without_a_diagnostic(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(argv, 1, stdout=b"", stderr=b"")

    monkeypatch.setattr(cue_runtime, "resolve", lambda: Path("/unused"))
    monkeypatch.setattr("tbhbdev.support.process.subprocess.run", fail)
    (finding,) = content_vet.check({}, SCHEMAS).refusals
    assert content_vet.format_refusal(finding).startswith("CUE validation failed.\n")


@pytest.mark.parametrize("subcommand", ["vet", "export"])
def test_vet_reports_timeout(monkeypatch: pytest.MonkeyPatch, subcommand: str) -> None:
    def slow(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if argv[1] == subcommand:
            raise subprocess.TimeoutExpired(argv, 30)
        return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(cue_runtime, "resolve", lambda: Path("/unused"))
    monkeypatch.setattr("tbhbdev.support.process.subprocess.run", slow)
    (finding,) = content_vet.check({}, SCHEMAS).refusals
    assert finding == content_vet.Finding("cue", "", "CUE validation timed out.")


def test_vet_reports_missing_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(
        *_args: object, **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        raise FileNotFoundError

    monkeypatch.setattr(cue_runtime, "resolve", lambda: Path("/unused"))
    monkeypatch.setattr("tbhbdev.support.process.subprocess.run", missing)
    (finding,) = content_vet.check({}, SCHEMAS).refusals
    assert finding == content_vet.Finding("cue", "", "/unused is not installed.")


def test_vet_requires_pinned_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing() -> Path:
        message = "cue 0.18.0 is not installed"
        raise cue_runtime.CUEError(message)

    monkeypatch.setattr(cue_runtime, "resolve", missing)
    with pytest.raises(cue_runtime.CUEError, match="is not installed"):
        content_vet.check({}, SCHEMAS)


@pytest.mark.parametrize("kind", sorted(content_vet.WORK_VARIANTS))
def test_lint_draft_per_type(kind: str) -> None:
    valid_meta, valid_body = parse_frontmatter(
        (TESTDATA / kind / "blocked-by.valid.md").read_text(encoding="utf-8")
    )
    assert (
        content_vet.lint(
            valid_body, kind, metadata=cast("content_vet.Json", valid_meta)
        ).refusals
        == ()
    )
    invalid_meta, invalid_body = parse_frontmatter(
        (TESTDATA / kind / "depends-on.invalid.md").read_text(encoding="utf-8")
    )
    (finding, *rest) = content_vet.lint(
        invalid_body, kind, metadata=cast("content_vet.Json", invalid_meta)
    ).refusals
    assert (finding.code, finding.path, rest) == ("cue", "metadata.depends_on", [])
    assert content_vet.section(finding) == "metadata"


def lint_valid(kind: str, drop: str | None = None, **change: str) -> list[str]:
    parsed, body = parse_frontmatter(
        (TESTDATA / kind / "blocked-by.valid.md").read_text(encoding="utf-8")
    )
    meta = {**cast("dict[str, object]", parsed), **change}
    if drop is not None:
        del meta[drop]
    result = content_vet.lint(body, kind, metadata=cast("content_vet.Json", meta))
    return [f.path for f in result.refusals]


def test_lint_feature_parent_is_optional_with_the_shipped_schema() -> None:
    assert lint_valid("feature", drop="parent") == []
    assert lint_valid("feature") == []
    assert lint_valid("feature", parent="not a ref") == ["metadata.parent"]


def test_lint_epic_still_requires_a_parent() -> None:
    assert lint_valid("epic", drop="parent") == ["metadata.parent"]


def test_lint_without_metadata_checks_the_body() -> None:
    text = "# Analysts can download reports\n\n## Outcome\n\nToo short.\n"
    result = content_vet.lint(text, "feature")
    assert {content_vet.section(f) for f in result.refusals} >= {"outcome"}
    assert content_vet.lint("no title", "feature").refusals == (
        content_vet.Finding(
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


def defect(
    status: str, *, reproduction: str, check: str, actual: str = ACTUAL
) -> content_vet.Json:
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
    assert content_vet.check(draft, SCHEMAS) == content_vet.CheckResult()


def test_unverified_defect_still_needs_the_failure() -> None:
    draft = defect("Unverified", reproduction="", check=OPEN_CHECK, actual="")
    result = content_vet.check(draft, SCHEMAS)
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
    result = content_vet.check(draft, SCHEMAS)
    assert any(item.path.startswith(path) for item in result.refusals)


def test_ready_defect_with_steps_and_a_regression_test() -> None:
    draft = defect("Ready", reproduction=STEPS, check=REGRESSION)
    assert content_vet.check(draft, SCHEMAS) == content_vet.CheckResult()


def test_non_defect_cannot_be_unverified() -> None:
    draft = normalize(
        f"# {TITLE}\n",
        object="issue",
        variant="Feature",
        metadata={"type": "Feature", "status": "Unverified"},
    )
    result = content_vet.check(draft, SCHEMAS, parent_type="Epic")
    assert result.refusals == (
        content_vet.Finding(
            "unverified-type", "metadata.status", "Only a Defect can be Unverified."
        ),
    )
    assert content_vet.guide(result.refusals[0]).startswith("Use Draft")


PARENT = IssueRef("example", "demo", 1)
CHILD = IssueRef("example", "demo", 2)
PRIVATE = IssueRef("example", "secret", 3)


@dataclass
class LinkFake:
    """Serve canned GitHub reads; a missing path is unreadable."""

    pages: dict[str, object] = field(default_factory=dict)

    def put(
        self,
        ref: IssueRef,
        kind: str = "Task",
        parent: IssueRef | None = None,
        children: int = 0,
    ) -> None:
        self.pages[ref.path] = {
            "id": 1000 + ref.number,
            "url": f"https://api.github.com{ref.path}",
            "type": {"name": kind},
            "updated_at": "v1",
            "sub_issues_summary": {"total": children},
            "parent_issue_url": f"https://api.github.com{parent.path}"
            if parent
            else None,
        }

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        assert method == "GET"
        assert payload is None
        if path not in self.pages:
            raise subprocess.CalledProcessError(1, ["gh"])
        return cast("Json", self.pages[path])

    def graphql(self, query: str, variables: Json) -> Json:
        raise AssertionError(query, variables)


def fake_for_link() -> LinkFake:
    api = LinkFake()
    api.put(PARENT, kind="Feature")
    api.put(CHILD)
    api.pages["/repos/example/demo"] = {
        "full_name": "example/demo",
        "visibility": "public",
    }
    api.pages["/repos/example/secret"] = {
        "full_name": "example/secret",
        "visibility": "private",
    }
    return api


def test_sub_issue_returns_numeric_ids() -> None:
    api = fake_for_link()

    assert checks.check_sub_issue(api, PARENT, CHILD) == (1001, 1002)


def test_second_parent_is_refused() -> None:
    api = fake_for_link()
    api.put(CHILD, parent=IssueRef("example", "demo", 9))

    with pytest.raises(Refused, match="already has a parent"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_unreadable_endpoint_is_refused() -> None:
    api = fake_for_link()
    del api.pages[CHILD.path]

    with pytest.raises(Refused, match="cannot read"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_endpoint_without_numeric_id_is_refused() -> None:
    api = fake_for_link()
    api.pages[CHILD.path] = {"id": "node"}

    with pytest.raises(Refused, match="cannot read"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_changed_version_is_refused() -> None:
    api = fake_for_link()

    with pytest.raises(Refused, match="changed since it was read"):
        checks.check_sub_issue(api, PARENT, CHILD, versions={CHILD.issue_id: "v0"})


def test_matching_version_is_accepted() -> None:
    api = fake_for_link()

    assert checks.check_sub_issue(api, PARENT, CHILD, versions={CHILD.issue_id: "v1"})


def test_illegal_parent_type_is_refused() -> None:
    api = fake_for_link()
    api.put(PARENT, kind="Task")

    with pytest.raises(Refused, match="cannot have a parent of type Task"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_depth_limit_is_refused() -> None:
    api = fake_for_link()
    above = None
    for number in range(100, 100 + checks.MAX_DEPTH - 1):
        ref = IssueRef("example", "demo", number)
        api.put(ref, kind="Feature", parent=above)
        above = ref
    api.put(PARENT, kind="Feature", parent=above)

    with pytest.raises(Refused, match="deeper than 8 levels"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_depth_at_the_limit_is_accepted() -> None:
    api = fake_for_link()
    above = None
    for number in range(100, 100 + checks.MAX_DEPTH - 2):
        ref = IssueRef("example", "demo", number)
        api.put(ref, kind="Feature", parent=above)
        above = ref
    api.put(PARENT, kind="Feature", parent=above)

    assert checks.check_sub_issue(api, PARENT, CHILD) == (1001, 1002)


def test_sub_issue_cycle_is_refused() -> None:
    api = fake_for_link()
    api.put(PARENT, kind="Feature", parent=CHILD)
    api.put(CHILD, kind="Feature")

    with pytest.raises(Refused, match="would form a cycle"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_self_sub_issue_is_refused() -> None:
    api = fake_for_link()

    with pytest.raises(Refused, match="would form a cycle"):
        checks.check_sub_issue(api, PARENT, PARENT)


def test_child_limit_is_refused() -> None:
    api = fake_for_link()
    api.put(PARENT, kind="Feature", children=checks.MAX_CHILDREN)

    with pytest.raises(Refused, match="already has 100 sub-issues"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_dependency_returns_numeric_ids() -> None:
    api = fake_for_link()
    api.pages[f"{PARENT.path}/dependencies/blocked_by?per_page=100"] = []

    assert checks.check_dependency(api, CHILD, PARENT) == (1002, 1001)


def test_cross_repository_dependency_on_private_issue_is_refused() -> None:
    api = fake_for_link()
    api.put(PRIVATE)

    with pytest.raises(Refused, match="public issue cannot depend on a private"):
        checks.check_dependency(api, CHILD, PRIVATE)


def test_cross_repository_dependency_from_private_issue_is_accepted() -> None:
    api = fake_for_link()
    api.put(PRIVATE)
    api.pages[f"{CHILD.path}/dependencies/blocked_by?per_page=100"] = []

    assert checks.check_dependency(api, PRIVATE, CHILD) == (1003, 1002)


def test_dependency_cycle_is_refused() -> None:
    api = fake_for_link()
    api.pages[f"{PARENT.path}/dependencies/blocked_by?per_page=100"] = [
        api.pages[CHILD.path]
    ]

    with pytest.raises(Refused, match="would form a cycle"):
        checks.check_dependency(api, CHILD, PARENT)


def test_transitive_dependency_cycle_with_a_shared_blocker_is_refused() -> None:
    api = fake_for_link()
    intermediate = IssueRef("example", "demo", 4)
    shared = IssueRef("example", "demo", 5)
    api.put(intermediate)
    api.put(shared)
    api.pages[f"{PARENT.path}/dependencies/blocked_by?per_page=100"] = [
        api.pages[shared.path],
        api.pages[intermediate.path],
    ]
    api.pages[f"{intermediate.path}/dependencies/blocked_by?per_page=100"] = [
        api.pages[shared.path],
        api.pages[CHILD.path],
    ]
    api.pages[f"{shared.path}/dependencies/blocked_by?per_page=100"] = []

    with pytest.raises(Refused, match="would form a cycle"):
        checks.check_dependency(api, CHILD, PARENT)


def test_self_dependency_is_refused() -> None:
    api = fake_for_link()

    with pytest.raises(Refused, match="cannot depend on itself"):
        checks.check_dependency(api, CHILD, CHILD)
