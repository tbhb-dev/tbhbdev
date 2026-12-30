"""Administrative requests for the organization's runner groups and webhooks."""

# cspell:words nottbhb

import json
from typing import TYPE_CHECKING

import httpx2
import pytest

from tbhbdev.admin import command, request
from tbhbdev.admin.audit import RefusedError
from tbhbdev.admin.policy import rules, webhook
from tbhbdev.testing.fixtures import admin_request

if TYPE_CHECKING:
    from pathlib import Path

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


GROUP = "/orgs/tbhb-dev/actions/runner-groups/8"
REPOS = f"{GROUP}/repositories"
ADD = f"{REPOS}/1500063928"
REPLACE = {"selected_repository_ids": [1500063928]}
RESTRICTED = {
    "visibility": "selected",
    "restricted_to_workflows": True,
    "selected_workflows": [AFAKT_MAIN],
}


@pytest.mark.parametrize(("path", "body"), [(ADD, None), (REPOS, REPLACE)])
def test_restore_after_selected_patch_clears_repositories(
    fake: admin_request.Fake, path: str, body: object
) -> None:
    fake.by_path["GET", GROUP] = httpx2.Response(200, json=RESTRICTED)
    fake.by_path["GET", REPOS] = httpx2.Response(
        200, json={"total_count": 1, "repositories": [{"id": 1500063928}]}
    )
    patch = {"name": "afakt", **RESTRICTED}
    request.call(fake.runtime, "PATCH", GROUP, patch, "test")
    assert json.loads(fake.requests[-1].content) == patch

    # GitHub clears membership on visibility: selected without repository IDs.
    fake.by_path["GET", REPOS] = httpx2.Response(
        200, json={"total_count": 0, "repositories": []}
    )
    with pytest.raises(RefusedError, match="broad_visibility"):
        request.call(fake.runtime, "PATCH", GROUP, patch, "test")

    fake.requests.clear()
    request.call(fake.runtime, "PUT", path, body, "test")
    reads = [GROUP, REPOS] if path == ADD else [GROUP]
    assert [
        r.url.path
        for r in fake.requests
        if r.method == "GET" and r.url.path.startswith(GROUP)
    ] == reads
    assert fake.requests[-1].method == "PUT"
    assert fake.requests[-1].url.path == path
    assert (json.loads(fake.requests[-1].content or b"null")) == body


@pytest.mark.parametrize(("path", "body"), [(ADD, None), (REPOS, REPLACE)])
@pytest.mark.parametrize(
    ("status", "group"),
    [
        (403, RESTRICTED),
        (200, None),
        (200, RESTRICTED | {"visibility": "all"}),
        (200, RESTRICTED | {"restricted_to_workflows": 1}),
        (200, RESTRICTED | {"selected_workflows": []}),
        (200, RESTRICTED | {"selected_workflows": [AFAKT_MAIN, "other"]}),
        (200, RESTRICTED | {"selected_workflows": [AFAKT_MAIN.replace("main", "dev")]}),
    ],
)
def test_repository_put_requires_live_restrictions(
    fake: admin_request.Fake, path: str, body: object, status: int, group: object
) -> None:
    fake.by_path["GET", GROUP] = httpx2.Response(status, json=group)
    fake.by_path["GET", REPOS] = httpx2.Response(
        200, json={"total_count": 0, "repositories": []}
    )
    with pytest.raises(RefusedError, match="broad_visibility"):
        request.call(fake.runtime, "PUT", path, body, "test")
    assert all(req.method != "PUT" for req in fake.requests)


@pytest.mark.parametrize(
    ("status", "count", "ids"),
    [
        (403, 0, []),
        (200, False, []),
        (200, 1, []),
        (200, 1, [7]),
        (200, 2, [1500063928]),
    ],
)
def test_add_refuses_other_or_unverified_membership(
    fake: admin_request.Fake, status: int, count: int, ids: list[int]
) -> None:
    fake.by_path["GET", GROUP] = httpx2.Response(200, json=RESTRICTED)
    fake.by_path["GET", REPOS] = httpx2.Response(
        status, json={"total_count": count, "repositories": [{"id": i} for i in ids]}
    )
    with pytest.raises(RefusedError, match="broad_visibility"):
        request.call(fake.runtime, "PUT", ADD, None, "test")
    assert all(req.method != "PUT" for req in fake.requests)


def test_add_afakt_again(fake: admin_request.Fake) -> None:
    fake.by_path["GET", GROUP] = httpx2.Response(200, json=RESTRICTED)
    fake.by_path["GET", REPOS] = httpx2.Response(
        200, json={"total_count": 1, "repositories": [{"id": 1500063928}]}
    )
    request.call(fake.runtime, "PUT", ADD, None, "test")
    assert fake.requests[-1].method == "PUT"
    assert fake.requests[-1].content == b""


# The webhook tests are here because test_reach_budget allows no other test file.
HOOKS = "/orgs/tbhb-dev/hooks"
# A slash, a quote, a bracket, and a non-ASCII letter have other spellings in JSON.
SIGNING = 'a/<"é' + "b" * 30
CONFIG: dict[str, object] = {
    "url": "https://example.tbhb.dev/webhooks/github",
    "content_type": "json",
    "insecure_ssl": "0",
    "secret": SIGNING,
}
BODY: dict[str, object] = {
    "name": "web",
    "active": True,
    "events": ["pull_request", "projects_v2_item"],
    "config": CONFIG,
}


@pytest.mark.parametrize("change", [{}, {"active": False}])
def test_accepted_body(change: dict[str, object]) -> None:
    assert rules.check("POST", HOOKS, BODY | change) == rules.Decision(
        allowed=True, code="allowed", path=HOOKS, permission="organization_hooks"
    )


@pytest.mark.parametrize(
    "body",
    [
        None,
        BODY | {"extra": 1},
        {key: value for key, value in BODY.items() if key != "active"},
        BODY | {"name": "email"},
        BODY | {"active": "true"},
        BODY | {"events": "push"},
        BODY | {"events": []},
        BODY | {"events": ["push", "push"]},
        BODY | {"events": ["*"]},
        BODY | {"events": ["Push"]},
        BODY | {"events": [1]},
        BODY | {"config": "url"},
        BODY | {"config": CONFIG | {"token": "x"}},
        BODY | {"config": {k: v for k, v in CONFIG.items() if k != "secret"}},
        BODY | {"config": CONFIG | {"content_type": "form"}},
        BODY | {"config": CONFIG | {"insecure_ssl": 0}},
        BODY | {"config": CONFIG | {"insecure_ssl": "1"}},
        BODY | {"config": CONFIG | {"secret": "b" * 31}},
        BODY | {"config": CONFIG | {"secret": ["b"] * 32}},
    ],
)
def test_refused_body(body: object) -> None:
    assert rules.check("POST", HOOKS, body) == rules.Decision(
        allowed=False, code="invalid_body", path=HOOKS
    )


@pytest.mark.parametrize(
    "url",
    [
        1,
        "http://example.tbhb.dev/hooks",
        "https://tbhb.dev/hooks",
        "https://tbhb.dev.example.com/",
        "https://x@tbhb.dev/",
        "https://nottbhb.dev/",
        "https://x@example.tbhb.dev/hooks",
        "https://x:y@example.tbhb.dev/hooks",
        "https://example.tbhb.dev:443/hooks",
        "https://example.tbhb.dev/hooks?a=1",
        "https://example.tbhb.dev/hooks?",
        "https://example.tbhb.dev/hooks#a",
        "https://example.tbhb.dev",
        "https://éxample.tbhb.dev/hooks",
        "https://example.com\\.tbhb.dev/hooks",
        "https://example.tbhb\t.dev/hooks",
        "https://[/hooks",
    ],
)
def test_refused_url(url: object) -> None:
    body = BODY | {"config": CONFIG | {"url": url}}
    assert rules.check("POST", HOOKS, body).code == "invalid_body"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("PATCH", HOOKS),
        ("PUT", HOOKS),
        ("PATCH", f"{HOOKS}/1"),
        ("PUT", f"{HOOKS}/1"),
        ("PATCH", f"{HOOKS}/1/config"),
        ("POST", f"{HOOKS}/1/config"),
        ("POST", f"{HOOKS}/1/pings"),
        ("POST", f"{HOOKS}/1/deliveries/2/attempts"),
        ("POST", "/repos/tbhb-dev/widget/hooks"),
    ],
)
def test_only_creating_passes(method: str, path: str) -> None:
    assert rules.check(method, path, BODY).code == "endpoint_denied"


@pytest.mark.parametrize(
    "body", [b"", b"[]", b"{}", b'{"config": 1}', b'{"config": {}}']
)
def test_body_without_a_secret(body: bytes) -> None:
    assert webhook.secret(body) == ""


@pytest.mark.parametrize(
    ("answer", "signing", "shown"),
    [
        ("plain text", "", "plain text"),
        (f"not JSON: {SIGNING}", SIGNING, "not JSON: [redacted]"),
        ('{"part": "' + "b" * 29 + '"}', "b" * 32, '{"part": "' + "b" * 29 + '"}'),
    ],
)
def test_without(answer: str, signing: str, shown: str) -> None:
    assert webhook.without(answer, signing) == shown


@pytest.mark.parametrize(
    "case",
    [(["--dry-run"], True, 0), ([], None, 3), ([], True, 1)],
)
def test_secret_stays_hidden(
    fake: admin_request.Fake,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: tuple[list[str], object, int],
) -> None:
    extra, active, status = case
    plain = json.dumps(SIGNING, ensure_ascii=False)
    hexed = plain.replace("/", "\\/").replace("<", "\\u003C").replace("é", "\\u00E9")
    reply = f"[{plain},{json.dumps(SIGNING)},{hexed}]"
    fake.by_path["POST", HOOKS] = httpx2.Response(422, text=reply)
    source = tmp_path / "webhook.json"
    source.write_text(json.dumps(BODY | {"active": active}))
    argv = ["call", "POST", HOOKS, "--json", str(source), "--reason", "test", *extra]

    assert command.main(argv, "admin", runtime=fake.runtime) == status

    out, err = capsys.readouterr()
    audit = (fake.runtime.audit.directory / "calls.jsonl").read_text()
    for text in (out, err, audit):
        assert "b" * 30 not in text
    hidden = json.dumps(["[redacted]"] * 3)
    assert out == (hidden if status == 1 else "")
    assert err == ("invalid_body\n" if status == 3 else "")
    assert bool(fake.reads) == (status == 1)
    if status == 1:
        assert json.loads(fake.requests[-1].content) == BODY
