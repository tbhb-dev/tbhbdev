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
    ("method", "path", "permission"),
    [
        ("GET", "/orgs/tbhb-dev/issue-types", "organization_issue_types"),
        ("POST", "/orgs/tbhb-dev/issue-types", "organization_issue_types"),
        ("GET", "/orgs/tbhb-dev/issue-types/42", "organization_issue_types"),
        ("PUT", "/orgs/tbhb-dev/issue-types/42", "organization_issue_types"),
        ("PATCH", "/orgs/tbhb-dev/issue-types/42", "organization_issue_types"),
        ("GET", "/orgs/tbhb-dev/issue-fields", "organization_issue_fields"),
        ("POST", "/orgs/tbhb-dev/issue-fields", "organization_issue_fields"),
        ("GET", "/orgs/tbhb-dev/issue-fields/42", "organization_issue_fields"),
        ("PATCH", "/orgs/tbhb-dev/issue-fields/42", "organization_issue_fields"),
        ("PUT", "/orgs/tbhb-dev/issue-fields/42", "organization_issue_fields"),
    ],
)
def test_org_issue_definitions_allowed(method: str, path: str, permission: str) -> None:
    assert policy.check(method, path, {} if method != "GET" else None) == (
        policy.Decision(allowed=True, code="allowed", path=path, permission=permission)
    )


@pytest.mark.parametrize(
    ("method", "path", "code"),
    [
        ("DELETE", "/orgs/tbhb-dev/issue-types/42", "endpoint_denied"),
        ("DELETE", "/orgs/tbhb-dev/issue-fields/42", "endpoint_denied"),
        ("GET", "/orgs/other-org/issue-types", "foreign_owner"),
        ("POST", "/orgs/other-org/issue-fields", "foreign_owner"),
    ],
)
def test_org_issue_definitions_refused(method: str, path: str, code: str) -> None:
    assert policy.check(method, path) == policy.Decision(
        allowed=False, code=code, path=path
    )


@pytest.mark.parametrize(
    "body",
    [
        {
            "query": (
                "mutation CreateWork($ownerId: ID!, $title: String!) {"
                " createProjectV2(input: {ownerId: $ownerId, title: $title}) {"
                " projectV2 { id number } } }"
            ),
            "variables": {"ownerId": "O_1", "title": "Work"},
        },
        {
            "query": (
                "mutation UpdateWork($id: ID!) {"
                ' updateProjectV2(input: {projectId: $id, title: "Work"}) {'
                " projectV2 { id } } }"
            ),
        },
        {
            "query": (
                "mutation CreateField($id: ID!) {"
                " createProjectV2Field(input: {"
                ' projectId: $id, dataType: SINGLE_SELECT, name: "Status",'
                ' singleSelectOptions: [{name: "Todo", color: BLUE, description: ""}]'
                " }) { projectV2Field { ... on ProjectV2SingleSelectField { id } } } }"
            ),
        },
        {
            "query": (
                "mutation UpdateField($id: ID!) {"
                " updateProjectV2Field(input: {"
                ' fieldId: $id, name: "Stage"'
                " }) { projectV2Field { ... on ProjectV2SingleSelectField { id } } } }"
            ),
        },
        {
            "query": (
                "mutation LinkRepo($projectId: ID!, $repoId: ID!) {"
                " linkProjectV2ToRepository(input: {"
                " projectId: $projectId, repositoryId: $repoId"
                " }) { repository { id } } }"
            ),
        },
        {
            "query": (
                "query OrgProject {"
                ' organization(login: "tbhb-dev") {'
                " id projectV2(number: 1) { id title }"
                " } }"
            ),
        },
        {
            "query": (
                "query OrgProjects($login: String!) {"
                " organization(login: $login) {"
                " projectsV2(first: 20) { nodes { id number } }"
                " } }"
            ),
            "variables": {"login": "tbhb-dev"},
        },
    ],
)
def test_graphql_project_operations_allowed(body: dict[str, object]) -> None:
    assert policy.check("POST", "/graphql", body) == policy.Decision(
        allowed=True,
        code="allowed",
        path="/graphql",
        permission="organization_projects",
    )


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (
            {
                "query": (
                    "mutation DeleteProject {"
                    ' deleteProjectV2(input: {projectId: "P_1"}) { projectV2 { id } }'
                    " }"
                ),
            },
            "project_deletion",
        ),
        (
            {
                "query": (
                    "mutation DeleteField {"
                    ' deleteProjectV2Field(input: {fieldId: "F_1"})'
                    " { projectV2Field { id } } }"
                ),
            },
            "project_deletion",
        ),
        (
            {
                "query": (
                    "mutation DeleteItem {"
                    ' deleteProjectV2Item(input: {projectId: "P_1", itemId: "I_1"})'
                    " { deletedItemId } }"
                ),
            },
            "project_deletion",
        ),
        (
            {
                "query": (
                    "mutation AliasedDelete {"
                    ' x: deleteProjectV2(input: {projectId: "P_1"})'
                    " { projectV2 { id } } }"
                ),
            },
            "project_deletion",
        ),
        (
            {
                "query": (
                    'query ForeignOrg { organization(login: "other-org") { id } }'
                ),
            },
            "foreign_owner",
        ),
        (
            {
                "query": (
                    "query ForeignOrgVar($login: String!) {"
                    " organization(login: $login) { id }"
                    " }"
                ),
                "variables": {"login": "other-org"},
            },
            "foreign_owner",
        ),
        (
            {
                "query": (
                    "mutation {"
                    ' createProjectV2(input: {ownerId: "O_1", title: "Work"})'
                    " { projectV2 { id } } }"
                ),
            },
            "unnamed_operation",
        ),
        (
            {
                "query": 'query { organization(login: "tbhb-dev") { id } }',
            },
            "unnamed_operation",
        ),
        (
            {
                "query": '{ organization(login: "tbhb-dev") { id } }',
            },
            "unnamed_operation",
        ),
        (
            {
                "query": (
                    "mutation AddItem {"
                    ' addProjectV2ItemById(input: {projectId: "P_1", contentId: "I_1"})'
                    " { item { id } } }"
                ),
            },
            "endpoint_denied",
        ),
        (
            {
                "query": "query Viewer { viewer { login } }",
            },
            "endpoint_denied",
        ),
        (
            {
                "query": (
                    "query OrgMembers {"
                    ' organization(login: "tbhb-dev")'
                    " { membersWithRole(first: 10) { nodes { login } } } }"
                ),
            },
            "endpoint_denied",
        ),
        (
            {
                "query": (
                    "mutation CreateWork {"
                    ' createProjectV2(input: {ownerId: "O_1", title: "Work"})'
                    " { projectV2 { id } } }"
                ),
                "operationName": "OtherName",
            },
            "endpoint_denied",
        ),
    ],
)
def test_graphql_project_operations_refused(body: dict[str, object], code: str) -> None:
    assert policy.check("POST", "/graphql", body) == policy.Decision(
        allowed=False, code=code, path="/graphql"
    )
