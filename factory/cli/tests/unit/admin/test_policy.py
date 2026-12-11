"""Policy rules for archives, issue definitions and main-only environments."""

# cspell:words bhbdev adget

import json
from pathlib import Path

import pytest

from tbhbdev.admin.policy import rules

ARCHIVE: dict[str, object] = {"archived": True}
OTHER_ENVIRONMENT = "/repos/tbhb-dev/widget/environments/test"


def test_archive_only_patch_is_allowed() -> None:
    assert rules.check("PATCH", "/repos/tbhb-dev/widget", ARCHIVE) == rules.Decision(
        allowed=True,
        code="allowed",
        path="/repos/tbhb-dev/widget",
        permission="administration",
    )


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PATCH", "/repos/tbhb-dev/widget", {"archived": False}),
        ("PATCH", "/repos/tbhb-dev/widget", {"archived": "true"}),
        ("PATCH", "/repos/tbhb-dev/widget", {"archived": 1}),
        ("PATCH", "/repos/tbhb-dev/widget", {"archived": None}),
        ("PATCH", "/repos/tbhb-dev/widget", {"archived": True, "description": "x"}),
        ("PATCH", "/repos/tbhb-dev/widget", {"archived": True, "has_issues": False}),
        ("PUT", "/repos/tbhb-dev/widget", ARCHIVE),
        ("DELETE", "/repos/tbhb-dev/widget", None),
        ("POST", "/repos/tbhb-dev/widget/transfer", {"new_owner": "other"}),
    ],
)
def test_repository_removal_variants_are_refused(
    method: str, path: str, body: object
) -> None:
    assert rules.check(method, path, body) == rules.Decision(
        allowed=False, code="repository_removal", path=rules.normalize(path)
    )


@pytest.mark.parametrize(
    "path",
    [
        "/repos/tbhb-dev/tbhbdev",
        "/REPOS/TBHB-DEV/TBHBDEV",
        "/repos/tbhb-dev/%74bhbdev",
    ],
)
def test_self_repository_cannot_be_archived(path: str) -> None:
    assert rules.check("PATCH", path, ARCHIVE) == rules.Decision(
        allowed=False, code="repository_removal", path="/repos/tbhb-dev/tbhbdev"
    )


@pytest.mark.parametrize(
    "path",
    [
        "/repos/tbhb-dev/gadget",
        "/REPOS/TBHB-DEV/GADGET",
        "/repos/tbhb-dev/%67adget",
    ],
)
def test_protected_repository_cannot_be_archived(path: str) -> None:
    protected = frozenset({"tbhb-dev/gadget"})
    assert rules.check("PATCH", path, ARCHIVE, protected=protected) == rules.Decision(
        allowed=False, code="repository_removal", path="/repos/tbhb-dev/gadget"
    )


def test_unprotected_repository_may_be_archived_when_protected_is_empty() -> None:
    assert rules.check(
        "PATCH", "/repos/tbhb-dev/gadget", ARCHIVE, protected=frozenset()
    ) == rules.Decision(
        allowed=True,
        code="allowed",
        path="/repos/tbhb-dev/gadget",
        permission="administration",
    )


def test_malformed_protected_list_refuses_archive_only() -> None:
    assert rules.check(
        "PATCH", "/repos/tbhb-dev/widget", ARCHIVE, protected=None
    ) == rules.Decision(
        allowed=False, code="repository_removal", path="/repos/tbhb-dev/widget"
    )
    assert rules.check(
        "PATCH", "/repos/tbhb-dev/widget", {"description": "x"}, protected=None
    ).allowed


def test_foreign_owner_archive_is_refused_as_foreign_owner() -> None:
    assert rules.check("PATCH", "/repos/other-org/widget", ARCHIVE) == rules.Decision(
        allowed=False, code="foreign_owner", path="/repos/other-org/widget"
    )


def test_non_archive_write_to_self_repository_still_passes() -> None:
    assert rules.check("PATCH", "/repos/tbhb-dev/tbhbdev", {"description": "x"}).allowed


@pytest.mark.parametrize(
    ("method", "path", "code", "permission"),
    [
        *[
            (m, f"/orgs/tbhb-dev/issue-{k}{s}", "allowed", f"organization_issue_{k}")
            for k in ("types", "fields")
            for m, s in (
                ("GET", ""),
                ("POST", ""),
                ("GET", "/42"),
                ("PATCH", "/42"),
                ("PUT", "/42"),
            )
        ],
        ("DELETE", "/orgs/tbhb-dev/issue-types/42", "endpoint_denied", ""),
        ("DELETE", "/orgs/tbhb-dev/issue-fields/42", "endpoint_denied", ""),
        ("GET", "/orgs/other-org/issue-types", "foreign_owner", ""),
        ("POST", "/orgs/other-org/issue-fields", "foreign_owner", ""),
    ],
)
def test_org_issue_definitions(
    method: str, path: str, code: str, permission: str
) -> None:
    assert rules.check(method, path, {} if method != "GET" else None) == (
        rules.Decision(
            allowed=code == "allowed", code=code, path=path, permission=permission
        )
    )


def test_approved_org_issue_descriptions() -> None:
    path = Path("org-issue-descriptions.json")
    descriptions: dict[str, dict[str, str]] = json.loads(
        path.read_text(encoding="utf-8")
    )
    assert descriptions == {
        "issue-types": {
            "Task": (
                "Part of a leaf that gets its own run. "
                "Sub-issue of one non-Task leaf or service record"
            ),
            "Change": (
                "Alters a running host, service or account, with its class, risk, "
                "plan, approver, rollback and verification"
            ),
            "Request": (
                "Asks the operator, or another role, "
                "for an action, access or information"
            ),
        },
        "issue-fields": {
            "ID": (
                "Immutable record identifier. "
                "Check it's unused across work items and decisions before writing"
            ),
            "Name": (
                "Human lookup slug from the filename. "
                "The native issue title stays the title"
            ),
            "Severity": "Impact of a defect, an incident or a problem",
        },
    }
    for family, entries in descriptions.items():
        endpoint = f"/orgs/tbhb-dev/{family}/42"
        for description in entries.values():
            assert rules.check("PATCH", endpoint, {"description": description}).allowed


@pytest.mark.parametrize(
    "query",
    [
        "mutation C { createProjectV2(input: {}) { projectV2 { id } } }",
        "mutation U { updateProjectV2(input: {}) { projectV2 { id } } }",
        "mutation CF { createProjectV2Field(input: {}) { projectV2Field { id } } }",
        (
            "mutation UF { updateProjectV2Field(input: {})"
            " { projectV2Field { ... on ProjectV2SingleSelectField { id } } } }"
        ),
        "mutation L { linkProjectV2ToRepository(input: {}) { repository { id } } }",
        (
            'query WorkProject { organization(login: "tbhb-dev") {'
            " projectV2(number: 1) { fields(first: 20) { nodes { __typename } } } } }"
        ),
    ],
)
def test_graphql_project_operations_allowed(query: str) -> None:
    assert rules.check("POST", "/graphql", {"query": query}) == rules.Decision(
        allowed=True,
        code="allowed",
        path="/graphql",
        permission="organization_projects",
    )


def test_graphql_org_query_with_variable_allowed() -> None:
    body: dict[str, object] = {
        "query": "query Q($l: String!) { organization(login: $l) { id } }",
        "variables": {"l": "tbhb-dev"},
    }
    assert rules.check("POST", "/graphql", body) == rules.Decision(
        allowed=True,
        code="allowed",
        path="/graphql",
        permission="organization_projects",
    )


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("mutation D { deleteProjectV2(input: {}) { id } }", "project_deletion"),
        ("mutation D { deleteProjectV2Field(input: {}) { id } }", "project_deletion"),
        ("mutation D { deleteProjectV2Item(input: {}) { id } }", "project_deletion"),
        ("mutation D { x: deleteProjectV2(input: {}) { id } }", "project_deletion"),
        ('query F { organization(login: "other-org") { id } }', "foreign_owner"),
        ('query U { user(login: "x") { id } }', "foreign_owner"),
        ("mutation { createProjectV2(input: {}) { id } }", "unnamed_operation"),
        ('query { organization(login: "tbhb-dev") { id } }', "unnamed_operation"),
        ('{ organization(login: "tbhb-dev") { id } }', "unnamed_operation"),
        ("mutation A { addProjectV2ItemById(input: {}) { id } }", "endpoint_denied"),
        ("query V { viewer { login } }", "endpoint_denied"),
        (
            'query M { organization(login: "tbhb-dev") { members { id } } }',
            "endpoint_denied",
        ),
        ("query B { ? }", "endpoint_denied"),
        ("query X bad { id }", "endpoint_denied"),
        ('query U { organization(login: "tbhb-dev") { id ', "endpoint_denied"),
        ("query B { $ }", "endpoint_denied"),
        ("query B { a: $ }", "endpoint_denied"),
        ('query B { organization(login: "tbhb-dev" { id } }', "endpoint_denied"),
        ("query O { organization(login: id) { id } }", "endpoint_denied"),
        ("subscription S { projectV2 { id } }", "endpoint_denied"),
    ],
)
def test_graphql_project_operations_refused(query: str, code: str) -> None:
    assert rules.check("POST", "/graphql", {"query": query}) == rules.Decision(
        allowed=False, code=code, path="/graphql"
    )


def test_graphql_foreign_var_and_mismatched_operation_name() -> None:
    assert rules.check(
        "POST",
        "/graphql",
        {
            "query": "query F($l: String!) { organization(login: $l) { id } }",
            "variables": {"l": "other"},
        },
    ) == rules.Decision(allowed=False, code="foreign_owner", path="/graphql")
    assert rules.check(
        "POST",
        "/graphql",
        {
            "query": "mutation C { createProjectV2(input: {}) { id } }",
            "operationName": "Other",
        },
    ) == rules.Decision(allowed=False, code="endpoint_denied", path="/graphql")
    assert rules.check(
        "POST", "/graphql", {"query": "query Q { id }", "variables": []}
    ) == rules.Decision(allowed=False, code="invalid_body", path="/graphql")
    assert rules.check("POST", "/graphql", {"query": ""}) == rules.Decision(
        allowed=False, code="endpoint_denied", path="/graphql"
    )


@pytest.mark.parametrize(
    ("path", "permission"),
    [
        ("/orgs/tbhb-dev/settings/billing/actions", "organization_administration"),
        ("/orgs/tbhb-dev/copilot/billing", "organization_copilot_seat_management"),
        ("/orgs/tbhb-dev/codespaces", "organization_codespaces"),
        ("/orgs/tbhb-dev/actions/hosted-runners", "organization_self_hosted_runners"),
        ("/orgs/tbhb-dev/actions/larger-runners", "organization_self_hosted_runners"),
    ],
)
def test_paid_segments_are_readable(path: str, permission: str) -> None:
    assert rules.check("GET", path) == rules.Decision(
        allowed=True, code="allowed", path=path, permission=permission
    )


MAIN_ONLY = [
    f"/repos/tbhb-dev/tbhbdev/environments/{name}"
    for name in ("go-vanity-staging", "go-vanity-production")
]
MAIN_ONLY_BODY: dict[str, object] = {
    "reviewers": [],
    "can_admins_bypass": False,
    "deployment_branch_policy": {
        "protected_branches": False,
        "custom_branch_policies": True,
    },
}


@pytest.mark.parametrize("path", MAIN_ONLY)
def test_main_only_environment_needs_no_reviewers(path: str) -> None:
    assert rules.check("PUT", path, MAIN_ONLY_BODY) == rules.Decision(
        allowed=True, code="allowed", path=path, permission="administration"
    )


@pytest.mark.parametrize("path", MAIN_ONLY)
@pytest.mark.parametrize(
    "change",
    [
        {"can_admins_bypass": True},
        {
            "deployment_branch_policy": {
                "protected_branches": True,
                "custom_branch_policies": False,
            }
        },
        {"wait_timer": 0},
    ],
)
def test_main_only_environment_keeps_the_other_guards(
    path: str, change: dict[str, object]
) -> None:
    decision = rules.check("PUT", path, {**MAIN_ONLY_BODY, "reviewers": [], **change})
    assert decision.code == "protection_weakening"


@pytest.mark.parametrize("path", MAIN_ONLY)
def test_main_only_environment_refuses_an_empty_body(path: str) -> None:
    assert rules.check("PUT", path, {}).code == "protection_weakening"


def test_other_environment_still_needs_reviewers() -> None:
    body = {**MAIN_ONLY_BODY, "prevent_self_review": True}
    assert rules.check("PUT", OTHER_ENVIRONMENT, body).code == "protection_weakening"


@pytest.mark.parametrize("path", MAIN_ONLY)
@pytest.mark.parametrize("body", [{"name": "main"}, {"name": "main", "type": "branch"}])
def test_main_branch_policy_is_allowed(path: str, body: dict[str, object]) -> None:
    policies = f"{path}/deployment-branch-policies"
    assert rules.check("POST", policies, body) == rules.Decision(
        allowed=True, code="allowed", path=policies, permission="administration"
    )


@pytest.mark.parametrize(
    ("method", "environment", "body"),
    [
        ("POST", MAIN_ONLY[0], {"name": "dev"}),
        ("POST", MAIN_ONLY[0], {"name": "*"}),
        ("POST", MAIN_ONLY[0], {"name": "Main"}),
        ("POST", MAIN_ONLY[0], {}),
        ("POST", MAIN_ONLY[0], {"name": "main", "type": "tag"}),
        ("POST", MAIN_ONLY[0], {"name": "main", "extra": 1}),
        ("POST", OTHER_ENVIRONMENT, {"name": "main"}),
        ("PUT", MAIN_ONLY[1], {"name": "main"}),
        ("PATCH", MAIN_ONLY[1], {"name": "dev"}),
        ("DELETE", MAIN_ONLY[1], None),
    ],
)
def test_other_branch_policy_writes_are_refused(
    method: str, environment: str, body: object
) -> None:
    decision = rules.check(method, f"{environment}/deployment-branch-policies", body)
    assert decision.code == "protection_weakening"
