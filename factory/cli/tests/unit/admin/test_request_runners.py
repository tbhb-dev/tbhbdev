"""Administrative requests for runner group updates."""

import json

import httpx2
import pytest

from tbhbdev.admin import request
from tbhbdev.admin.audit import RefusedError
from tbhbdev.testing.fixtures import admin_request

fake = admin_request.fake

RUNNER_GROUP = "/orgs/tbhb-dev/actions/runner-groups/7"
AFAKT_MAIN = "tbhb-dev/afakt/.github/workflows/vz.yml@refs/heads/main"


@pytest.mark.parametrize(
    ("status", "count", "ids", "allowed"),
    [
        (200, 1, [1500063928], True),
        (200, 1, [7], False),
        (200, 2, [1500063928, 7], False),
        (200, 2, [1500063928], False),
        (200, 1, [1500063928, 7], False),
        (200, None, [], False),
        (403, 1, [1500063928], False),
    ],
)
def test_public_runner_patch_checks_membership(
    fake: admin_request.Fake,
    status: int,
    count: int | None,
    ids: list[int],
    allowed: bool,
) -> None:
    path = RUNNER_GROUP
    body = {
        "name": "afakt",
        "restricted_to_workflows": True,
        "selected_workflows": [AFAKT_MAIN],
    }
    fake.by_path["GET", path] = httpx2.Response(200, json={"visibility": "selected"})
    fake.by_path["GET", f"{path}/repositories"] = (
        httpx2.Response(status, text="invalid")
        if count is None
        else httpx2.Response(
            status,
            json={"total_count": count, "repositories": [{"id": i} for i in ids]},
        )
    )
    if allowed:
        request.call(fake.runtime, "PATCH", path, body, "test")
        assert [
            (req.method, req.url.path)
            for req in fake.requests
            if req.url.path.startswith(path)
        ] == [
            ("GET", path),
            ("GET", f"{path}/repositories"),
            ("PATCH", path),
        ]
        assert json.loads(fake.requests[-1].content) == body
    else:
        with pytest.raises(RefusedError, match="broad_visibility"):
            request.call(fake.runtime, "PATCH", path, body, "test")
        assert all(req.method != "PATCH" for req in fake.requests)


@pytest.mark.parametrize(
    "body",
    [
        {"name": "afakt", "allows_public_repositories": True},
        {
            "name": "afakt",
            "restricted_to_workflows": True,
            "selected_workflows": [AFAKT_MAIN],
        },
    ],
)
@pytest.mark.parametrize(("status", "visibility"), [(200, "all"), (403, "selected")])
def test_runner_patch_requires_selected_group(
    fake: admin_request.Fake, body: dict[str, object], status: int, visibility: str
) -> None:
    path = RUNNER_GROUP
    fake.by_path["GET", path] = httpx2.Response(status, json={"visibility": visibility})
    fake.by_path["GET", f"{path}/repositories"] = httpx2.Response(
        200, json={"total_count": 1, "repositories": [{"id": 1500063928}]}
    )
    with pytest.raises(RefusedError, match="broad_visibility"):
        request.call(fake.runtime, "PATCH", path, body, "test")
    assert all(req.method != "PATCH" for req in fake.requests)


def test_disable_public_access_on_other_runner_group(fake: admin_request.Fake) -> None:
    path = RUNNER_GROUP
    body = {"name": "other", "allows_public_repositories": False}
    request.call(fake.runtime, "PATCH", path, body, "test")
    assert [req.method for req in fake.requests if req.url.path.startswith(path)] == [
        "PATCH"
    ]


@pytest.mark.parametrize(
    ("restriction", "allowed"),
    [
        ({"restricted_to_workflows": True, "selected_workflows": [AFAKT_MAIN]}, True),
        ({"restricted_to_workflows": False, "selected_workflows": [AFAKT_MAIN]}, False),
        ({"restricted_to_workflows": 1, "selected_workflows": [AFAKT_MAIN]}, False),
        ({"selected_workflows": [AFAKT_MAIN]}, False),
        ({"restricted_to_workflows": True}, False),
        ({"restricted_to_workflows": True, "selected_workflows": []}, False),
        ({"restricted_to_workflows": True, "selected_workflows": AFAKT_MAIN}, False),
        (
            {
                "restricted_to_workflows": True,
                "selected_workflows": [AFAKT_MAIN, AFAKT_MAIN.replace("main", "dev")],
            },
            False,
        ),
    ],
)
def test_enable_public_access_checks_live_workflows(
    fake: admin_request.Fake, restriction: dict[str, object], allowed: bool
) -> None:
    path = RUNNER_GROUP
    body = {"name": "afakt", "allows_public_repositories": True}
    fake.by_path["GET", path] = httpx2.Response(
        200, json={"visibility": "selected", **restriction}
    )
    fake.by_path["GET", f"{path}/repositories"] = httpx2.Response(
        200, json={"total_count": 1, "repositories": [{"id": 1500063928}]}
    )
    if allowed:
        request.call(fake.runtime, "PATCH", path, body, "test")
        assert fake.requests[-1].method == "PATCH"
        assert json.loads(fake.requests[-1].content) == body
    else:
        with pytest.raises(RefusedError, match="broad_visibility"):
            request.call(fake.runtime, "PATCH", path, body, "test")
        assert all(req.method != "PATCH" for req in fake.requests)
