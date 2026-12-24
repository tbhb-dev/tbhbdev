"""Policy rules for archives, organization settings, and main-only environments."""

# cspell:words bhbdev adget

import json
from pathlib import Path

import pytest

from tbhbdev.admin.policy import rules

ARCHIVE: dict[str, object] = {"archived": True}
PREVIEWS = "/repos/tbhb-dev/afakt/environments/cloudflare-previews"
RENOVATE_APPROVAL = "/repos/tbhb-dev/afakt/environments/renovate-approval"
VANITY_ENVIRONMENTS = [
    f"/repos/tbhb-dev/tbhbdev/environments/go-vanity-{stage}"
    for stage in ("staging", "production")
]
NO_FIELDS: dict[str, object] = {}
PROTECTED_BRANCHES = {"protected_branches": True, "custom_branch_policies": False}
CUSTOM_BRANCHES = {"protected_branches": False, "custom_branch_policies": True}
MAIN_ONLY: dict[str, object] = {
    "reviewers": [],
    "can_admins_bypass": False,
    "deployment_branch_policy": CUSTOM_BRANCHES,
}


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
        ("POST", "/orgs/tbhb-dev/repos", {"name": "widget", "visibility": "public"}),
        ("POST", "/orgs/tbhb-dev/repos", {"name": "widget", "private": False}),
        ("POST", "/orgs/tbhb-dev/repos", {"name": "widget"}),
        ("PATCH", "/repos/tbhb-dev/widget", {"visibility": "public"}),
        ("PATCH", "/REPOS/TBHB-DEV/%77idget/", {"visibility": "Public"}),
        ("PATCH", "/repos/tbhb-dev/other", {"private": False}),
    ],
)
def test_repository_visibility_allowed(method: str, path: str, body: object) -> None:
    assert rules.check(method, path, body) == rules.Decision(
        allowed=True,
        code="allowed",
        path=rules.normalize(path),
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


@pytest.mark.parametrize(
    ("method", "path", "code"),
    [
        ("GET", "/orgs/tbhb-dev/hooks", "allowed"),
        ("DELETE", "/orgs/tbhb-dev/hooks/42", "allowed"),
        ("POST", "/orgs/tbhb-dev/hooks", "endpoint_denied"),
        ("PATCH", "/orgs/tbhb-dev/hooks/42", "endpoint_denied"),
        ("GET", "/orgs/tbhb-dev/hooks/42", "endpoint_denied"),
        ("DELETE", "/orgs/tbhb-dev/hooks", "endpoint_denied"),
        ("DELETE", "/orgs/tbhb-dev/hooks/name", "endpoint_denied"),
        ("DELETE", "/orgs/tbhb-dev/hooks/42/deliveries/7", "endpoint_denied"),
        ("GET", "/orgs/other-org/hooks", "foreign_owner"),
        ("DELETE", "/orgs/other-org/hooks/42", "foreign_owner"),
    ],
)
def test_org_webhooks(method: str, path: str, code: str) -> None:
    assert rules.check(method, path) == rules.Decision(
        allowed=code == "allowed",
        code=code,
        path=path,
        permission="organization_hooks" if code == "allowed" else "",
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


@pytest.mark.parametrize(
    ("method", "path", "code", "permission"),
    [
        ("GET", "/orgs/tbhb-dev/packages", "allowed", "packages"),
        (
            "GET",
            "/orgs/tbhb-dev/packages?package_type=container",
            "allowed",
            "packages",
        ),
        (
            "GET",
            "/orgs/tbhb-dev/packages/container/tbhbdev-events",
            "allowed",
            "packages",
        ),
        (
            "GET",
            "/orgs/tbhb-dev/packages/container/tbhbdev-events/versions",
            "allowed",
            "packages",
        ),
        (
            "DELETE",
            "/orgs/tbhb-dev/packages/container/tbhbdev-events",
            "endpoint_denied",
            "",
        ),
        (
            "POST",
            "/orgs/tbhb-dev/packages/container/tbhbdev-events/restore",
            "endpoint_denied",
            "",
        ),
        ("GET", "/orgs/tbhb-dev/packages/npm/tbhbdev-events", "endpoint_denied", ""),
        (
            "GET",
            "/orgs/tbhb-dev/packages/container/tbhbdev-events/other",
            "endpoint_denied",
            "",
        ),
        (
            "GET",
            "/orgs/other-org/packages/container/tbhbdev-events",
            "foreign_owner",
            "",
        ),
    ],
)
def test_org_container_packages_are_readable_only(
    method: str, path: str, code: str, permission: str
) -> None:
    decision = rules.check(method, path)
    assert (decision.allowed, decision.code, decision.permission) == (
        code == "allowed",
        code,
        permission,
    )


@pytest.mark.parametrize("path", [*VANITY_ENVIRONMENTS, PREVIEWS, RENOVATE_APPROVAL])
@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("PUT", "", MAIN_ONLY),
        ("POST", "/deployment-branch-policies", {"name": "main"}),
        ("POST", "/deployment-branch-policies", {"name": "main", "type": "branch"}),
        ("GET", "/deployment-branch-policies", None),
    ],
)
def test_main_only_environments_deploy_only_from_main(
    path: str, method: str, suffix: str, body: object
) -> None:
    assert rules.check(method, f"{path}{suffix}", body) == rules.Decision(
        allowed=True,
        code="allowed",
        path=f"{path}{suffix}",
        permission="administration",
    )


@pytest.mark.parametrize("path", [*VANITY_ENVIRONMENTS, PREVIEWS, RENOVATE_APPROVAL])
@pytest.mark.parametrize(
    ("code", "method", "suffix", "body"),
    [
        ("protection_weakening", "PUT", "", NO_FIELDS),
        ("protection_weakening", "PUT", "", {**MAIN_ONLY, "can_admins_bypass": True}),
        (
            "protection_weakening",
            "PUT",
            "",
            {**MAIN_ONLY, "deployment_branch_policy": PROTECTED_BRANCHES},
        ),
        ("protection_weakening", "PUT", "", {**MAIN_ONLY, "wait_timer": 0}),
        ("endpoint_denied", "POST", "/deployment-branch-policies", {"name": "dev"}),
        ("endpoint_denied", "POST", "/deployment-branch-policies", {"name": "*"}),
        ("endpoint_denied", "POST", "/deployment-branch-policies", NO_FIELDS),
        (
            "endpoint_denied",
            "POST",
            "/deployment-branch-policies",
            {"name": "main", "type": "tag"},
        ),
        ("endpoint_denied", "DELETE", "/deployment-branch-policies", None),
    ],
)
def test_main_only_environments_refuse_anything_else(
    path: str, code: str, method: str, suffix: str, body: object
) -> None:
    assert rules.check(method, f"{path}{suffix}", body) == rules.Decision(
        allowed=False, code=code, path=f"{path}{suffix}"
    )


OTHER_ENVIRONMENTS = [
    "/repos/tbhb-dev/afakt/environments/cloudflare-production",
    "/repos/tbhb-dev/tbhbdev/environments/cloudflare-previews",
    "/repos/tbhb-dev/afakt/environments/go-vanity-staging",
]


@pytest.mark.parametrize("path", OTHER_ENVIRONMENTS)
def test_preview_policy_does_not_extend_to_other_environments(path: str) -> None:
    assert rules.check("PUT", path, MAIN_ONLY).code == "protection_weakening"
    policies = f"{path}/deployment-branch-policies"
    assert rules.check("POST", policies, {"name": "main"}).code == "endpoint_denied"


@pytest.mark.parametrize(
    "name",
    [
        "CLOUDFLARE_API_TOKEN_STORYBOOK",
        "CLOUDFLARE_API_TOKEN_DOCS",
        "CLOUDFLARE_API_TOKEN_DOCS_LATEST",
        "CLOUDFLARE_API_TOKEN_STORYBOOK_LATEST",
        "CLOUDFLARE_ACCOUNT_ID",
    ],
)
def test_preview_secret_writes(name: str) -> None:
    path = f"{PREVIEWS}/secrets/{name}"
    assert rules.check("PUT", path).permission == "environments"
    assert rules.check("DELETE", path).code == "endpoint_denied"
    for other in OTHER_ENVIRONMENTS:
        assert rules.check("PUT", f"{other}/secrets/{name}").allowed


def test_preview_secret_names() -> None:
    assert rules.check("GET", f"{PREVIEWS}/secrets/public-key").allowed
    assert rules.check("PUT", f"{PREVIEWS}/secrets/OTHER").code == "endpoint_denied"
    latest = f"{PREVIEWS}/secrets/CLOUDFLARE_API_TOKEN_STORYBOOK_LATEST_OTHER"
    assert rules.check("PUT", latest).code == "endpoint_denied"


def test_renovate_approval_requires_custom_branch_policies_and_no_reviewers() -> None:
    body = {
        "reviewers": [{"type": "User", "id": 1}],
        "can_admins_bypass": False,
        "prevent_self_review": True,
        "deployment_branch_policy": PROTECTED_BRANCHES,
    }
    assert rules.check("PUT", RENOVATE_APPROVAL, body).code == "protection_weakening"


@pytest.mark.parametrize("name", ["PIN_APPROVER_CLIENT_ID", "PIN_APPROVER_PRIVATE_KEY"])
@pytest.mark.parametrize("lowercase", [False, True])
def test_renovate_approval_secret_writes(name: str, lowercase: bool) -> None:
    if lowercase:
        name = name.lower()
    path = f"{RENOVATE_APPROVAL}/secrets/{name}"
    assert rules.check("PUT", path).permission == "environments"
    assert rules.check("DELETE", path).code == "endpoint_denied"
    for other in (PREVIEWS, *OTHER_ENVIRONMENTS):
        assert rules.check("PUT", f"{other}/secrets/{name}").code == "endpoint_denied"


def test_renovate_approval_secret_names() -> None:
    secrets = f"{RENOVATE_APPROVAL}/secrets"
    assert rules.check("GET", f"{secrets}/public-key").allowed
    assert (
        rules.check("PUT", f"{secrets}/CLOUDFLARE_ACCOUNT_ID").code == "endpoint_denied"
    )
    assert rules.check("PUT", secrets).code == "endpoint_denied"


@pytest.mark.parametrize("stage", ["staging", "production"])
def test_cache_account_id_rotation(stage: str) -> None:
    path = f"/repos/tbhb-dev/tbhbdev/environments/bazel-r2-cache-{stage}"
    assert rules.check("PUT", f"{path}/secrets/CLOUDFLARE_ACCOUNT_ID").allowed


@pytest.mark.parametrize(
    ("owner", "allowed", "code"),
    [("tbhb-dev", True, "allowed"), ("other", False, "foreign_owner")],
)
@pytest.mark.parametrize("verb", ["rerun-failed-jobs", "cancel"])
def test_rerun_and_cancel_are_limited_to_owned_runs(
    owner: str, allowed: bool, code: str, verb: str
) -> None:
    path = f"/repos/{owner}/widget/actions/runs/7/{verb}"
    decision = rules.check("POST", path)
    assert (decision.allowed, decision.code) == (allowed, code)
    assert decision.permission == ("actions" if allowed else "")


@pytest.mark.parametrize("tail", ["x/rerun-failed-jobs", "7/rerun", "x/cancel"])
def test_other_run_endpoints_stay_denied(tail: str) -> None:
    path = f"/repos/tbhb-dev/widget/actions/runs/{tail}"
    assert rules.check("POST", path).code == "endpoint_denied"


def test_public_runner_group() -> None:
    path = "/orgs/tbhb-dev/actions/runner-groups"
    body = {
        "name": "g",
        "visibility": "selected",
        "selected_repository_ids": [1500063928],
        "allows_public_repositories": True,
        "restricted_to_workflows": True,
    }
    assert rules.check("POST", path, body).allowed
    for key in ("visibility", "selected_repository_ids"):
        assert (
            rules.check("POST", path, {k: v for k, v in body.items() if k != key}).code
            == "broad_visibility"
        )
    for change in (
        {"visibility": "all"},
        {"selected_repository_ids": list[int]()},
        {"selected_repository_ids": [7]},
        {"selected_repository_ids": [1500063928, 7]},
        {"selected_repository_ids": [1500063928.0]},
        {"allows_public_repositories": 1},
        {"restricted_to_workflows": False},
        {"selected_workflows": ["other"]},
    ):
        assert rules.check("POST", path, body | change).code == "broad_visibility"
    assert not rules.check("PUT", path, body).allowed
    assert not rules.check("POST", "/orgs/tbhb-dev/actions/variables", body).allowed


@pytest.mark.parametrize(("method", "suffix"), [("POST", ""), ("PATCH", "/7")])
def test_afakt_runner_workflows(method: str, suffix: str) -> None:
    path = f"/orgs/tbhb-dev/actions/runner-groups{suffix}"
    workflow = "tbhb-dev/afakt/.github/workflows/vz.yml@refs/heads/main"
    body = {
        "visibility": "selected",
        "selected_repository_ids": [1500063928],
        "allows_public_repositories": True,
        "restricted_to_workflows": True,
        "selected_workflows": [workflow],
    }
    if method == "PATCH":
        del body["selected_repository_ids"]
        del body["visibility"]
        del body["allows_public_repositories"]
    assert rules.check(method, path, body).allowed
    pair = [workflow, workflow.replace("vz.yml", "test.yaml")]
    assert rules.check(method, path, body | {"selected_workflows": pair}).allowed
    for invalid in (
        workflow.replace("afakt", "other"),
        workflow.replace("refs/heads/main", "main"),
        workflow.replace("heads", "tags"),
        workflow.replace("main", "dev"),
        workflow.replace("vz", "*"),
        workflow.replace("vz", "../vz"),
        workflow.replace(".yml", ".txt"),
        None,
    ):
        mixed = body | {"selected_workflows": [workflow, invalid]}
        assert rules.check(method, path, mixed).code == "broad_visibility"
    for change in (
        {"selected_workflows": workflow},
        {"selected_workflows": list[str]()},
        {"selected_repository_ids": [7]},
        {"allows_public_repositories": 1},
        {"restricted_to_workflows": False},
    ):
        assert rules.check(method, path, body | change).code == "broad_visibility"
    del body["restricted_to_workflows"]
    assert rules.check(method, path, body).code == "broad_visibility"
    if method == "POST":
        body["restricted_to_workflows"] = True
        del body["allows_public_repositories"]
        assert rules.check(method, path, body).code == "broad_visibility"


@pytest.mark.parametrize(
    ("prefix", "permission"),
    [
        ("/repos/tbhb-dev/afakt", "administration"),
        ("/orgs/tbhb-dev", "organization_administration"),
    ],
)
def test_fork_approval(prefix: str, permission: str) -> None:
    path = f"{prefix}/actions/permissions/fork-pr-contributor-approval"
    strict = {"approval_policy": "all_external_contributors"}
    assert rules.check("GET", path).permission == permission
    assert rules.check("PUT", path, strict).permission == permission
    for body in (
        None,
        {"approval_policy": "first_time_contributors"},
        {"approval_policy": "first_time_contributors_new_to_github"},
        strict | {"extra": "value"},
    ):
        assert rules.check("PUT", path, body).code == "protection_weakening"
    for method in ("POST", "PATCH", "DELETE"):
        assert not rules.check(method, path, strict).allowed
    other = "/repos/tbhb-dev/widget/actions/permissions/fork-pr-contributor-approval"
    assert not rules.check("GET", other).allowed
    assert not rules.check("PUT", other, strict).allowed


@pytest.mark.parametrize(
    ("suffix", "body"),
    [
        ("7/repositories/1500063928", None),
        ("7/repositories", {"selected_repository_ids": [1500063928]}),
        ("8/repositories/7", None),
        ("8/repositories/1500063928", {}),
        ("8/repositories", {"selected_repository_ids": [7]}),
        ("8/repositories", {"selected_repository_ids": [1500063928, 7]}),
        ("8/repositories", {"selected_repository_ids": [1500063928.0]}),
        ("8/repositories", {"selected_repository_ids": [1500063928], "extra": 1}),
    ],
)
def test_refuse_other_runner_repository_puts(suffix: str, body: object) -> None:
    path = f"/orgs/tbhb-dev/actions/runner-groups/{suffix}"
    assert rules.check("PUT", path, body).code == "broad_visibility"
