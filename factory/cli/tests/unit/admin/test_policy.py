"""Policy rules for repository archives and organization issue definitions."""

# cspell:words bhbdev adget

import json
from pathlib import Path

import pytest

from tbhbdev.admin import policy

ARCHIVE: dict[str, object] = {"archived": True}


def test_archive_only_patch_is_allowed() -> None:
    assert policy.check("PATCH", "/repos/tbhb-dev/widget", ARCHIVE) == policy.Decision(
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
    assert policy.check(method, path, body) == policy.Decision(
        allowed=False, code="repository_removal", path=policy.normalize(path)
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
    assert policy.check("PATCH", path, ARCHIVE) == policy.Decision(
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
    assert policy.check("PATCH", path, ARCHIVE, protected=protected) == policy.Decision(
        allowed=False, code="repository_removal", path="/repos/tbhb-dev/gadget"
    )


def test_unprotected_repository_may_be_archived_when_protected_is_empty() -> None:
    assert policy.check(
        "PATCH", "/repos/tbhb-dev/gadget", ARCHIVE, protected=frozenset()
    ) == policy.Decision(
        allowed=True,
        code="allowed",
        path="/repos/tbhb-dev/gadget",
        permission="administration",
    )


def test_malformed_protected_list_refuses_archive_only() -> None:
    assert policy.check(
        "PATCH", "/repos/tbhb-dev/widget", ARCHIVE, protected=None
    ) == policy.Decision(
        allowed=False, code="repository_removal", path="/repos/tbhb-dev/widget"
    )
    assert policy.check(
        "PATCH", "/repos/tbhb-dev/widget", {"description": "x"}, protected=None
    ).allowed


def test_foreign_owner_archive_is_refused_as_foreign_owner() -> None:
    assert policy.check("PATCH", "/repos/other-org/widget", ARCHIVE) == policy.Decision(
        allowed=False, code="foreign_owner", path="/repos/other-org/widget"
    )


def test_non_archive_write_to_self_repository_still_passes() -> None:
    assert policy.check(
        "PATCH", "/repos/tbhb-dev/tbhbdev", {"description": "x"}
    ).allowed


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
    assert policy.check(method, path, {} if method != "GET" else None) == (
        policy.Decision(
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
            assert policy.check("PATCH", endpoint, {"description": description}).allowed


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
    assert policy.check("POST", "/graphql", {"query": query}) == policy.Decision(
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
    assert policy.check("POST", "/graphql", body) == policy.Decision(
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
    assert policy.check("POST", "/graphql", {"query": query}) == policy.Decision(
        allowed=False, code=code, path="/graphql"
    )


def test_graphql_foreign_var_and_mismatched_operation_name() -> None:
    assert policy.check(
        "POST",
        "/graphql",
        {
            "query": "query F($l: String!) { organization(login: $l) { id } }",
            "variables": {"l": "other"},
        },
    ) == policy.Decision(allowed=False, code="foreign_owner", path="/graphql")
    assert policy.check(
        "POST",
        "/graphql",
        {
            "query": "mutation C { createProjectV2(input: {}) { id } }",
            "operationName": "Other",
        },
    ) == policy.Decision(allowed=False, code="endpoint_denied", path="/graphql")
    assert policy.check(
        "POST", "/graphql", {"query": "query Q { id }", "variables": []}
    ) == policy.Decision(allowed=False, code="invalid_body", path="/graphql")
    assert policy.check("POST", "/graphql", {"query": ""}) == policy.Decision(
        allowed=False, code="endpoint_denied", path="/graphql"
    )
