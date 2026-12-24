"""Administrative requests for Go module release protections."""

import json

import httpx2
import pytest

from tbhbdev.admin import request
from tbhbdev.admin.audit import RefusedError
from tbhbdev.testing.fixtures import admin_request
from tbhbdev.testing.fixtures.admin_request import Fake, environment_with

fake = admin_request.fake

PREVIEWS = "/repos/tbhb-dev/afakt/environments/cloudflare-previews"
RENOVATE_APPROVAL = "/repos/tbhb-dev/afakt/environments/renovate-approval"
RELEASE_ENVIRONMENT = "/repos/tbhb-dev/tbhbdev/environments/go-module-release"
RELEASE_BRANCH_POLICIES = f"{RELEASE_ENVIRONMENT}/deployment-branch-policies"
VANITY_STAGING = "/repos/tbhb-dev/tbhbdev/environments/go-vanity-staging"
RELEASE_RULESET = "/repos/tbhb-dev/tbhbdev/rulesets"
INSTALLATIONS = "/orgs/tbhb-dev/installations"
CUSTOM_BRANCHES = {"protected_branches": False, "custom_branch_policies": True}
RELEASE_ENVIRONMENT_BODY: dict[str, object] = {
    "reviewers": [],
    "can_admins_bypass": False,
    "deployment_branch_policy": CUSTOM_BRANCHES,
}
PUT_RELEASE_ENVIRONMENT = ("PUT", RELEASE_ENVIRONMENT, RELEASE_ENVIRONMENT_BODY, "test")


@pytest.mark.parametrize(
    ("status", "app_id"),
    [(200, 12345), (200, 12346), (200, "12345"), (403, 12345), (302, 12345)],
)
def test_release_tag_bypass_uses_the_installed_release_app(
    fake: Fake, status: int, app_id: object
) -> None:
    fake.by_path["GET", INSTALLATIONS] = httpx2.Response(
        status,
        json={"installations": [{"app_id": app_id, "app_slug": "tbhb-dev-releases"}]},
    )
    body: dict[str, object] = {
        "name": "go-module-tag-creation",
        "target": "tag",
        "enforcement": "active",
        "conditions": {
            "ref_name": {
                "include": [
                    "refs/tags/factory/config/v*",
                    "refs/tags/factory/support/v*",
                    "refs/tags/factory/x/v*",
                ],
                "exclude": [],
            }
        },
        "bypass_actors": [
            {"actor_id": 12345, "actor_type": "Integration", "bypass_mode": "always"}
        ],
        "rules": [{"type": "creation"}],
    }
    allowed = status == 200 and app_id == 12345
    if allowed:
        result, _ = request.call(fake.runtime, "POST", RELEASE_RULESET, body, "test")
        assert result == 200
    else:
        code = "redirect_refused" if status == 302 else "protection_weakening"
        with pytest.raises(RefusedError, match=rf"^{code}$"):
            request.call(fake.runtime, "POST", RELEASE_RULESET, body, "test")
    assert any(req.url.path == RELEASE_RULESET for req in fake.requests) == allowed


@pytest.mark.parametrize("path", [RELEASE_ENVIRONMENT, PREVIEWS, RENOVATE_APPROVAL])
@pytest.mark.parametrize("branch_status", [200, 422])
def test_new_environment_deploys_only_from_main(
    fake: Fake, path: str, branch_status: int
) -> None:
    policies = f"{path}/deployment-branch-policies"
    put = ("PUT", path, RELEASE_ENVIRONMENT_BODY, "test")
    fake.by_path["GET", path] = httpx2.Response(404, json={})
    fake.by_path["POST", policies] = httpx2.Response(branch_status, json={})
    assert request.call(fake.runtime, *put)[0] == branch_status
    calls = [req for req in fake.requests if "/environments/" in req.url.path]
    assert [(req.method, req.url.path) for req in calls] == [
        ("GET", path),
        ("PUT", path),
        ("POST", policies),
    ]
    assert json.loads(calls[1].content) == RELEASE_ENVIRONMENT_BODY
    assert json.loads(calls[2].content) == {"name": "main", "type": "branch"}
    if branch_status == 422:
        fake.by_path["GET", path] = environment_with(branches=CUSTOM_BRANCHES)
        fake.by_path["GET", policies] = httpx2.Response(
            200, json={"total_count": 0, "branch_policies": []}
        )
        fake.by_path["POST", policies] = httpx2.Response(200, json={})
        assert request.call(fake.runtime, *put)[0] == 200


def test_previews_refuse_an_extra_branch_before_writing(fake: Fake) -> None:
    fake.by_path["GET", PREVIEWS] = environment_with(branches=CUSTOM_BRANCHES)
    fake.by_path["GET", f"{PREVIEWS}/deployment-branch-policies"] = httpx2.Response(
        200,
        json={
            "total_count": 2,
            "branch_policies": [
                {"name": "main", "type": "branch"},
                {"name": "dev", "type": "branch"},
            ],
        },
    )
    with pytest.raises(RefusedError, match=r"^protection_weakening$"):
        request.call(fake.runtime, "PUT", PREVIEWS, RELEASE_ENVIRONMENT_BODY, "test")
    assert all(
        req.method == "GET" for req in fake.requests if "/environments/" in req.url.path
    )


def test_release_environment_refuses_administrator_bypass(fake: Fake) -> None:
    body = {**RELEASE_ENVIRONMENT_BODY, "can_admins_bypass": True}
    with pytest.raises(RefusedError, match=r"^protection_weakening$"):
        request.call(fake.runtime, "PUT", RELEASE_ENVIRONMENT, body, "test")
    assert not fake.requests


@pytest.mark.parametrize(
    ("status", "branch", "kind", "error"),
    [
        (200, "main", "branch", None),
        (200, "other", "branch", "protection_weakening"),
        (200, "main", "tag", "protection_weakening"),
        (403, "main", "branch", "environment_unreadable"),
        (200, None, "branch", "environment_unreadable"),
    ],
)
def test_release_environment_put_refuses_other_branch_policies(
    fake: Fake, status: int, branch: str | None, kind: str, error: str | None
) -> None:
    fake.by_path["GET", RELEASE_ENVIRONMENT] = environment_with(
        branches=CUSTOM_BRANCHES
    )
    fake.by_path["GET", RELEASE_BRANCH_POLICIES] = httpx2.Response(
        status,
        json={"total_count": 1, "branch_policies": [{"name": branch, "type": kind}]}
        if branch
        else {},
    )
    if error is None:
        assert request.call(fake.runtime, *PUT_RELEASE_ENVIRONMENT)[0] == 200
    else:
        with pytest.raises(RefusedError, match=rf"^{error}$"):
            request.call(fake.runtime, *PUT_RELEASE_ENVIRONMENT)
    assert ("PUT" in [req.method for req in fake.requests]) == (error is None)
    assert all(
        req.url.path != RELEASE_BRANCH_POLICIES or req.method == "GET"
        for req in fake.requests
    )


@pytest.mark.parametrize("stage", ["staging", "production"])
@pytest.mark.parametrize("existing", [None, CUSTOM_BRANCHES])
def test_vanity_environment_put_limits_it_to_main(
    fake: Fake, stage: str, existing: object
) -> None:
    path = f"/repos/tbhb-dev/tbhbdev/environments/go-vanity-{stage}"
    policies = f"{path}/deployment-branch-policies"
    fake.by_path["GET", path] = environment_with(branches=existing)
    fake.by_path["GET", policies] = httpx2.Response(
        200, json={"total_count": 0, "branch_policies": []}
    )
    result = request.call(fake.runtime, "PUT", path, RELEASE_ENVIRONMENT_BODY, "test")
    assert result[0] == 200
    calls = [req for req in fake.requests if "/environments/" in req.url.path]
    assert [(req.method, req.url.path) for req in calls if req.method != "GET"] == [
        ("PUT", path),
        ("POST", policies),
    ]
    assert json.loads(calls[-1].content) == {"name": "main", "type": "branch"}


def test_vanity_environment_put_refuses_other_branch_policies(fake: Fake) -> None:
    path = f"{VANITY_STAGING}/deployment-branch-policies"
    fake.by_path["GET", VANITY_STAGING] = environment_with(branches=CUSTOM_BRANCHES)
    fake.by_path["GET", path] = httpx2.Response(
        200,
        json={"total_count": 1, "branch_policies": [{"name": "dev", "type": "branch"}]},
    )
    with pytest.raises(RefusedError, match=r"^protection_weakening$"):
        request.call(
            fake.runtime, "PUT", VANITY_STAGING, RELEASE_ENVIRONMENT_BODY, "test"
        )
    assert "PUT" not in [req.method for req in fake.requests]


@pytest.mark.parametrize(
    ("existing", "error"), [(None, None), (CUSTOM_BRANCHES, "environment_unreadable")]
)
def test_vanity_environment_put_reads_a_missing_policy_list_by_its_policy(
    fake: Fake, existing: object, error: str | None
) -> None:
    policies = f"{VANITY_STAGING}/deployment-branch-policies"
    fake.by_path["GET", VANITY_STAGING] = environment_with(branches=existing)
    fake.by_path["GET", policies] = httpx2.Response(404, json={})
    call = (fake.runtime, "PUT", VANITY_STAGING, RELEASE_ENVIRONMENT_BODY, "test")
    if error is not None:
        with pytest.raises(RefusedError, match=rf"^{error}$"):
            request.call(*call)
        assert "PUT" not in [req.method for req in fake.requests]
        return
    assert request.call(*call)[0] == 200
    posts = [
        req
        for req in fake.requests
        if "/environments/" in req.url.path and req.method != "GET"
    ]
    assert [(req.method, req.url.path) for req in posts] == [
        ("PUT", VANITY_STAGING),
        ("POST", policies),
    ]
    assert json.loads(posts[1].content) == {"name": "main", "type": "branch"}
