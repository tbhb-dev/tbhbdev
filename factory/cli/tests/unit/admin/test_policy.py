"""Policy rules for archive-only repository writes and protected repositories."""

# cspell:words bhbdev adget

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
        ("GET", "/orgs/tbhb-dev/issue-types", "allowed", "organization_issue_types"),
        ("POST", "/orgs/tbhb-dev/issue-types", "allowed", "organization_issue_types"),
        ("GET", "/orgs/tbhb-dev/issue-types/42", "allowed", "organization_issue_types"),
        ("PUT", "/orgs/tbhb-dev/issue-types/42", "allowed", "organization_issue_types"),
        (
            "PATCH",
            "/orgs/tbhb-dev/issue-types/42",
            "allowed",
            "organization_issue_types",
        ),
        ("GET", "/orgs/tbhb-dev/issue-fields", "allowed", "organization_issue_fields"),
        ("POST", "/orgs/tbhb-dev/issue-fields", "allowed", "organization_issue_fields"),
        (
            "GET",
            "/orgs/tbhb-dev/issue-fields/42",
            "allowed",
            "organization_issue_fields",
        ),
        (
            "PATCH",
            "/orgs/tbhb-dev/issue-fields/42",
            "allowed",
            "organization_issue_fields",
        ),
        (
            "PUT",
            "/orgs/tbhb-dev/issue-fields/42",
            "allowed",
            "organization_issue_fields",
        ),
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


@pytest.mark.parametrize(
    ("query", "variables"),
    [
        ("mutation C { createProjectV2(input: {}) { projectV2 { id } } }", None),
        ("mutation U { updateProjectV2(input: {}) { projectV2 { id } } }", None),
        (
            (
                "mutation CF { createProjectV2Field(input: {})"
                " { projectV2Field { ... on ProjectV2SingleSelectField { id } } } }"
            ),
            None,
        ),
        (
            (
                "mutation UF { updateProjectV2Field(input: {})"
                " { projectV2Field { ... on ProjectV2SingleSelectField { id } } } }"
            ),
            None,
        ),
        (
            "mutation L { linkProjectV2ToRepository(input: {}) { repository { id } } }",
            None,
        ),
        ('query Q { organization(login: "tbhb-dev") { id } }', None),
        (
            (
                "query QV($l: String!)"
                " { organization(login: $l) { projectV2(number: 1) { id } } }"
            ),
            {"l": "tbhb-dev"},
        ),
    ],
)
def test_graphql_project_operations_allowed(
    query: str, variables: dict[str, object] | None
) -> None:
    body: dict[str, object] = {"query": query}
    if variables is not None:
        body["variables"] = variables
    assert policy.check("POST", "/graphql", body) == policy.Decision(
        allowed=True,
        code="allowed",
        path="/graphql",
        permission="organization_projects",
    )


@pytest.mark.parametrize(
    ("query", "extra", "code"),
    [
        ("mutation D { deleteProjectV2(input: {}) { id } }", {}, "project_deletion"),
        (
            "mutation D { deleteProjectV2Field(input: {}) { id } }",
            {},
            "project_deletion",
        ),
        (
            "mutation D { deleteProjectV2Item(input: {}) { id } }",
            {},
            "project_deletion",
        ),
        ("mutation D { x: deleteProjectV2(input: {}) { id } }", {}, "project_deletion"),
        ('query F { organization(login: "other-org") { id } }', {}, "foreign_owner"),
        (
            "query FV($l: String!) { organization(login: $l) { id } }",
            {"variables": {"l": "other-org"}},
            "foreign_owner",
        ),
        ("mutation { createProjectV2(input: {}) { id } }", {}, "unnamed_operation"),
        ('query { organization(login: "tbhb-dev") { id } }', {}, "unnamed_operation"),
        ('{ organization(login: "tbhb-dev") { id } }', {}, "unnamed_operation"),
        (
            "mutation A { addProjectV2ItemById(input: {}) { id } }",
            {},
            "endpoint_denied",
        ),
        ("query V { viewer { login } }", {}, "endpoint_denied"),
        (
            'query M { organization(login: "tbhb-dev") { membersWithRole { id } } }',
            {},
            "endpoint_denied",
        ),
        (
            "mutation C { createProjectV2(input: {}) { id } }",
            {"operationName": "Other"},
            "endpoint_denied",
        ),
    ],
)
def test_graphql_project_operations_refused(
    query: str, extra: dict[str, object], code: str
) -> None:
    assert policy.check("POST", "/graphql", {"query": query, **extra}) == (
        policy.Decision(allowed=False, code=code, path="/graphql")
    )
