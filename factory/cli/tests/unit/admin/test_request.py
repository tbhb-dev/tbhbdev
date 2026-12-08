"""Fake Connect and GitHub only; refusal must precede both."""

# cspell:words Jheader

import base64
import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy from collections.abc import Callable

import httpx2
import pytest
from conftest import SAFE_ENVIRONMENT
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from tbhbdev import secrets
from tbhbdev.admin import command as admin
from tbhbdev.admin import policy, request
from tbhbdev.admin.audit import Audit, RefusedError
from tbhbdev.gh_app import api as gh_app_api
from tbhbdev.gh_app import runtime as gh_app_runtime

if TYPE_CHECKING:
    from collections.abc import Callable

TOKEN = "fake-installation-value"  # noqa: S105  # Stub credential.


@dataclass
class Fake:
    runtime: request.Runtime
    key: str = field(repr=False)
    reads: list[str]
    requests: list[httpx2.Request]
    reply: httpx2.Response = field(
        default_factory=lambda: httpx2.Response(200, json={"ok": True})
    )
    failure: str = ""
    by_method: dict[str, httpx2.Response] = field(default_factory=dict)
    by_path: dict[tuple[str, str], httpx2.Response] = field(default_factory=dict)
    stores: list[int] = field(default_factory=list)


def assert_before_record(tmp_path: Path, req: httpx2.Request) -> None:
    # The durable before record must exist before even installation lookup.
    entries = [
        json.loads(line)
        for line in (tmp_path / "audit/calls.jsonl").read_text().splitlines()
    ]
    # Each request has its own durable before record, even when a lookup
    # for the same call finished in between.
    assert any(
        e["phase"] == "before" and e["method"] == req.method
        for e in entries
        if not req.url.path.endswith(("/installation", "/access_tokens"))
    ) or req.url.path.endswith(("/installation", "/access_tokens"))


@pytest.fixture
def fake(tmp_path: Path, config_file: Path) -> Fake:
    settings = request.Settings(item="item-admin", vault="vault-admin")
    config_file.write_text(
        f'[admin]\nvault = "{settings.vault}"\nitem = "{settings.item}"\n'
    )
    key = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )
    reads: list[str] = []
    requests: list[httpx2.Request] = []
    stores: list[int] = []

    class Reader:
        def read(self, ref: str, /) -> str:
            reads.append(ref)
            if result.failure == "store":
                raise secrets.SecretsError(TOKEN)
            return "" if result.failure == "empty" else key

    def transport(req: httpx2.Request) -> httpx2.Response:
        requests.append(req)
        assert_before_record(tmp_path, req)
        if result.failure == "network":
            raise httpx2.ReadError(TOKEN)
        if req.url.path.endswith("/installation"):
            return httpx2.Response(200, json={"id": 7})
        if req.url.path.endswith("/access_tokens"):
            if result.failure == "token":
                return httpx2.Response(422, json={"message": f"{TOKEN} {key}"})
            return httpx2.Response(
                201, json={"token": TOKEN, "expires_at": "2030-01-01T00:00:00Z"}
            )
        if result.failure == "call":
            raise httpx2.ReadError(TOKEN)
        return result.by_path.get(
            (req.method, req.url.path), result.by_method.get(req.method, result.reply)
        )

    (tmp_path / "enabled").touch()
    env = gh_app_runtime.Env(
        tmp_path,
        lambda: 1800000000,
        lambda: (stores.append(1), Reader())[1],
        gh_app_runtime.run_openssl,
        httpx2.MockTransport(transport),
    )
    result = Fake(
        request.Runtime(Audit(tmp_path / "audit"), env, tmp_path / "enabled", settings),
        key,
        reads,
        requests,
        stores=stores,
    )
    return result


@pytest.mark.parametrize(
    ("method", "path", "body", "code"),
    [
        ("DELETE", "/repos/tbhb-dev/widget", None, "repository_removal"),
        (
            "PATCH",
            "/repos/tbhb-dev/widget",
            {"visibility": "public"},
            "public_visibility",
        ),
        ("GET", "/graphql", None, "endpoint_denied"),
        ("PUT", "/orgs/tbhb-dev/rulesets/28092610", {}, "protection_weakening"),
        *[
            (
                "POST",
                "/repos/tbhb-dev/widget/rulesets",
                {
                    "name": "main",
                    "target": "branch",
                    "enforcement": "active",
                    "bypass_actors": [],
                    "rules": [{"type": kind}],
                },
                "protection_weakening",
            )
            for kind in (["deletion"], {"a": 1})
        ],
    ],
)
def test_no_io_on_refusal(
    fake: Fake, method: str, path: str, body: object, code: str
) -> None:
    with pytest.raises(RefusedError, match=f"^{code}$"):
        request.call(fake.runtime, method, path, body, "test")
    assert fake.reads == []
    assert fake.requests == []
    entries = (fake.runtime.audit.directory / "calls.jsonl").read_text().splitlines()
    assert len(entries) == 1
    assert json.loads(entries[0])["decision"] == "refuse"


@pytest.mark.parametrize(
    ("method", "path", "target", "permissions"),
    [
        ("GET", "/repos/tbhb-dev/widget", "tbhb-dev/widget", {"metadata": "read"}),
        (
            "PATCH",
            "/repos/tbhb-dev/widget",
            "tbhb-dev/widget",
            {"administration": "write"},
        ),
        (
            "GET",
            "/orgs/tbhb-dev/actions/secrets/build",
            "tbhb-dev",
            {"organization_secrets": "read"},
        ),
        (
            "GET",
            "/orgs/tbhb-dev/issue-fields",
            "tbhb-dev",
            {"issue_fields": "read"},
        ),
        (
            "GET",
            "/orgs/tbhb-dev/issue-types",
            "tbhb-dev",
            {"issue_types": "read"},
        ),
        (
            "PUT",
            "/orgs/tbhb-dev/actions/secrets/build/repositories/8",
            "tbhb-dev",
            {"organization_secrets": "write"},
        ),
        (
            "GET",
            "/repos/tbhb-dev/widget/contents/file",
            "tbhb-dev/widget",
            {"contents": "read"},
        ),
        (
            "GET",
            "/repos/tbhb-dev/widget/environments/test",
            "tbhb-dev/widget",
            {"environments": "read"},
        ),
        (
            "POST",
            "/repos/tbhb-dev/widget/pulls",
            "tbhb-dev/widget",
            {"pull_requests": "write"},
        ),
    ],
)
def test_scope_and_real_mint(
    fake: Fake, method: str, path: str, target: str, permissions: dict[str, str]
) -> None:
    assert request.call(fake.runtime, method, path, None, "test") == (
        200,
        '{"ok":true}',
    )
    assert fake.reads == ["op://vault-admin/item-admin/private_key"]
    assert fake.requests[0].url.path == (
        f"/repos/{target}/installation"
        if "/" in target
        else f"/orgs/{target}/installation"
    )
    expected: dict[str, object] = {"permissions": permissions}
    if "/" in target:
        expected["repositories"] = ["widget"]
    assert json.loads(fake.requests[1].content) == expected
    decision = policy.check(method, path)
    assert request.scope(decision, method) == (target, permissions)
    jwt = fake.requests[0].headers["authorization"].split()[1]
    assert (
        json.loads(base64.urlsafe_b64decode(jwt.split(".")[1] + "=="))["iss"]
        == "5733271"
    )
    assert fake.requests[2].headers["authorization"] == f"Bearer {TOKEN}"
    assert fake.requests[2].url.path == path
    assert fake.requests[2].method == method
    assert fake.requests[2].content == b""
    request.call(fake.runtime, method, path, None, "again")
    assert len(fake.reads) == 2
    assert len(fake.requests) == 6
    text = (fake.runtime.audit.directory / "calls.jsonl").read_text()
    assert TOKEN not in text
    assert fake.key not in text
    entries = [json.loads(line) for line in text.splitlines()]
    assert [r["phase"] for r in entries] == ["before", "after", "before", "after"]
    assert entries[1]["status"] == 200
    assert entries[0]["status"] is None
    assert entries[0]["method"] == method
    assert entries[0]["reason"] == "test"
    assert len({r["id"] for r in entries}) == 2
    assert repr(fake.runtime).find(fake.key) == -1


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        ("store", "credential_unavailable"),
        ("empty", "credential_unavailable"),
        ("network", "request_failed"),
        ("token", "request_failed (HTTP 422)"),
        ("call", "request_failed"),
    ],
)
def test_failures_are_safe(
    fake: Fake, capsys: pytest.CaptureFixture[str], failure: str, code: str
) -> None:
    fake.failure = failure
    assert (
        admin.main(
            ["call", "GET", "/repos/tbhb-dev/widget", "--reason", "test"],
            "admin",
            runtime=fake.runtime,
        )
        == 3
    )
    assert capsys.readouterr() == ("", f"{code}\n")
    text = (fake.runtime.audit.directory / "calls.jsonl").read_text()
    assert TOKEN not in text
    assert fake.key not in text
    entry = json.loads(text.splitlines()[-1])
    assert entry["code"] == code
    assert entry["phase"] == "after"
    assert entry["status"] is None


def test_dry_run(fake: Fake) -> None:
    assert request.call(
        fake.runtime, "GET", "/repos/tbhb-dev/widget", None, "test", dry_run=True
    ) == (0, "")
    assert fake.reads == fake.requests == []


@pytest.mark.parametrize(
    "settings",
    [request.Settings(item="item-admin"), request.Settings(vault="vault-admin")],
)
def test_missing_runtime_credentials(fake: Fake, settings: request.Settings) -> None:
    runtime = replace(fake.runtime, settings=settings)
    with pytest.raises(RefusedError, match=r"^credential_unavailable$"):
        request.private_key(runtime)
    assert fake.stores == fake.reads == fake.requests == []


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (
            httpx2.Response(302, headers={"Location": "https://example.com"}),
            "redirect_refused",
        ),
        (
            httpx2.Response(200, content=b"x" * (request.MAX_RESPONSE + 1)),
            "response_too_large",
        ),
    ],
)
def test_response_limits(fake: Fake, reply: httpx2.Response, code: str) -> None:
    fake.reply = reply
    with pytest.raises(RefusedError, match=f"^{code}$"):
        request.call(fake.runtime, "GET", "/repos/tbhb-dev/widget", None, "test")
    assert len(fake.requests) == 3


def test_redaction_and_json_body(
    fake: Fake, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    fake.reply = httpx2.Response(
        200, text=f"{TOKEN} {fake.key} eyJheader.payload.signature"
    )
    source = tmp_path / "body.json"
    source.write_text('{"has_wiki": false, "description": "example"}')
    assert (
        admin.main(
            [
                "call",
                "PATCH",
                "/repos/tbhb-dev/widget",
                "--json",
                str(source),
                "--reason",
                "test",
            ],
            "admin",
            runtime=fake.runtime,
        )
        == 0
    )
    assert capsys.readouterr() == ("[redacted] [redacted] [redacted]", "")
    assert fake.requests[-1].content == b'{"description":"example","has_wiki":false}'
    assert fake.key not in repr(fake)


def test_wire_path_keeps_case_and_drops_the_query(fake: Fake) -> None:
    request.call(
        fake.runtime,
        "PUT",
        "/repos/TBHB-dev/widget/contents/README.md?ref=x",
        {},
        "test",
    )
    assert fake.requests[-1].url.raw_path == (
        b"/repos/TBHB-dev/widget/contents/README.md"
    )


def test_response_cap_boundary(fake: Fake) -> None:
    fake.reply = httpx2.Response(200, content=b"x" * request.MAX_RESPONSE)
    assert (
        len(
            request.call(fake.runtime, "GET", "/repos/tbhb-dev/widget", None, "test")[1]
        )
        == request.MAX_RESPONSE
    )


def test_default_runtime(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    runtime = request.default_runtime()
    assert isinstance(runtime.env, gh_app_runtime.Env)
    assert runtime.audit.directory == tmp_path / "tbhb/admin-app"
    assert runtime.marker == tmp_path / "tbhb/admin-app/enabled"
    monkeypatch.delenv("XDG_STATE_HOME")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert (
        request.default_runtime().audit.directory
        == tmp_path / ".local/state/tbhb/admin-app"
    )


def test_explicit_http_options(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:

    original: Callable[..., httpx2.Client] = httpx2.Client
    options: list[dict[str, object]] = []

    def client(**kwargs: object) -> httpx2.Client:
        options.append(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(httpx2, "Client", client)
    request.call(fake.runtime, "GET", "/repos/tbhb-dev/widget", None, "test")
    last = options[-1]
    assert last["timeout"] == gh_app_api.TIMEOUT
    assert last["follow_redirects"] is False
    assert last["trust_env"] is False
    assert last["base_url"] == "https://api.github.com"
    assert last["transport"] is fake.runtime.env.transport
    assert cast("dict[str, str]", last["headers"]) == {
        "Authorization": f"Bearer {TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
    }


def test_redaction_without_pem_structure() -> None:
    assert (
        request.redact("fake-value fake-credential", "fake-value", "fake-credential")
        == "[redacted] [redacted]"
    )


def test_invalid_utf8_response(fake: Fake) -> None:
    fake.reply = httpx2.Response(200, content=b"\xff")
    assert request.call(
        fake.runtime, "GET", "/repos/tbhb-dev/widget", None, "test"
    ) == (
        200,
        "\ufffd",
    )


def test_reused_mint_preserves_installation_arguments(fake: Fake) -> None:
    fake.runtime.audit.append({"phase": "before"})
    found: list[int] = []
    minted = gh_app_api.mint_token(
        fake.runtime.env,
        app_id="5733271",
        pem=fake.key,
        repository="tbhb-dev/widget",
        permissions={"administration": "write"},
        known_installation=7,
        installation_found=found.append,
    )
    assert minted.token == TOKEN
    assert found == [7]
    assert len(fake.requests) == 1
    assert fake.requests[0].url.path == "/app/installations/7/access_tokens"


ENVIRONMENT = "/repos/tbhb-dev/widget/environments/prod"
ENVIRONMENT_BODY = {
    **SAFE_ENVIRONMENT,
    "reviewers": [{"type": "Team", "id": 5}, {"type": "User", "id": 1}],
}


def environment_with(
    *people: tuple[str, int], branches: object = None, timer: int = 0
) -> httpx2.Response:
    rules = [
        {
            "type": "required_reviewers",
            "reviewers": [{"type": t, "reviewer": {"id": i}} for t, i in people],
        },
        {"type": "wait_timer", "wait_timer": timer},
    ]
    return httpx2.Response(
        200, json={"protection_rules": rules, "deployment_branch_policy": branches}
    )


def put_environment(fake: Fake) -> tuple[int, str]:
    return request.call(fake.runtime, "PUT", ENVIRONMENT, ENVIRONMENT_BODY, "test")


def test_environment_put_looks_up_then_writes(fake: Fake) -> None:
    fake.by_method["GET"] = environment_with(("User", 1), ("Team", 5))
    assert put_environment(fake)[0] == 200
    assert [r.method for r in fake.requests if "environments" in r.url.path] == [
        "GET",
        "PUT",
    ]


def test_environment_put_may_send_exactly_the_current_reviewers(fake: Fake) -> None:
    fake.by_method["GET"] = environment_with(("User", 1), ("Team", 5))
    assert put_environment(fake)[0] == 200


def test_the_reviewer_lookup_carries_the_callers_reason(fake: Fake) -> None:
    fake.by_method["GET"] = environment_with(("User", 1), ("Team", 5))
    request.call(fake.runtime, "PUT", ENVIRONMENT, ENVIRONMENT_BODY, "why-env")
    entries = [
        json.loads(line)
        for line in (fake.runtime.audit.directory / "calls.jsonl")
        .read_text()
        .splitlines()
    ]
    assert {(e["method"], e["reason"]) for e in entries} == {
        ("GET", "why-env"),
        ("PUT", "why-env"),
    }


def test_environment_put_may_set_reviewers_on_one_without(fake: Fake) -> None:
    fake.by_method["GET"] = httpx2.Response(
        200, json={"protection_rules": [], "deployment_branch_policy": None}
    )
    assert put_environment(fake)[0] == 200


@pytest.mark.parametrize(
    "branches", [None, SAFE_ENVIRONMENT["deployment_branch_policy"]]
)
def test_environment_put_keeps_or_narrows_the_branch_policy(
    fake: Fake, branches: object
) -> None:
    fake.by_method["GET"] = environment_with(
        ("User", 1), ("Team", 5), branches=branches
    )
    assert put_environment(fake)[0] == 200


@pytest.mark.parametrize(
    "branches",
    [
        {"protected_branches": False, "custom_branch_policies": True},
        {"protected_branches": True, "custom_branch_policies": True},
        {"protected_branches": False, "custom_branch_policies": False},
        {},
    ],
)
def test_environment_put_that_widens_a_branch_policy_is_refused(
    fake: Fake, branches: object
) -> None:
    fake.by_method["GET"] = environment_with(
        ("User", 1), ("Team", 5), branches=branches
    )
    with pytest.raises(RefusedError, match=r"^protection_weakening$"):
        put_environment(fake)
    assert "PUT" not in [r.method for r in fake.requests]


@pytest.mark.parametrize("timer", [1, 30, 43200])
def test_environment_put_that_would_reset_a_wait_timer_is_refused(
    fake: Fake, timer: int
) -> None:
    fake.by_method["GET"] = environment_with(("User", 1), ("Team", 5), timer=timer)
    with pytest.raises(RefusedError, match=r"^protection_weakening$"):
        put_environment(fake)
    assert "PUT" not in [r.method for r in fake.requests]


def test_environment_put_passes_with_a_zero_or_absent_wait_timer(fake: Fake) -> None:
    fake.by_method["GET"] = environment_with(("User", 1), ("Team", 5), timer=0)
    assert put_environment(fake)[0] == 200
    fake.by_method["GET"] = httpx2.Response(
        200, json={"protection_rules": [], "deployment_branch_policy": None}
    )
    assert put_environment(fake)[0] == 200


def test_the_largest_wait_timer_rule_counts(fake: Fake) -> None:
    rules = [
        {"type": "wait_timer", "wait_timer": 0},
        {"type": "wait_timer", "wait_timer": 5},
    ]
    fake.by_method["GET"] = httpx2.Response(
        200, json={"protection_rules": rules, "deployment_branch_policy": None}
    )
    with pytest.raises(RefusedError, match=r"^protection_weakening$"):
        put_environment(fake)


def test_environment_put_on_a_new_environment_passes(fake: Fake) -> None:
    fake.by_method["GET"] = httpx2.Response(404, json={})
    assert put_environment(fake)[0] == 200


RELEASE_ENVIRONMENT = "/repos/tbhb-dev/tbhbdev/environments/go-module-release"
RELEASE_BRANCH_POLICIES = f"{RELEASE_ENVIRONMENT}/deployment-branch-policies"
RELEASE_RULESET = "/repos/tbhb-dev/tbhbdev/rulesets"
INSTALLATIONS = "/orgs/tbhb-dev/installations"
RELEASE_ENVIRONMENT_BODY: dict[str, object] = {
    "reviewers": [],
    "can_admins_bypass": False,
    "deployment_branch_policy": {
        "protected_branches": False,
        "custom_branch_policies": True,
    },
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
    excluded: list[str] = []
    body = {
        "name": "go-module-tag-creation",
        "target": "tag",
        "enforcement": "active",
        "conditions": {
            "ref_name": {
                "include": ["refs/tags/factory/config/v*", "refs/tags/factory/x/v*"],
                "exclude": excluded,
            }
        },
        "bypass_actors": [
            {"actor_id": 12345, "actor_type": "Integration", "bypass_mode": "always"}
        ],
        "rules": [{"type": "creation"}],
    }
    allowed = status == 200 and app_id == 12345
    if allowed:
        assert (
            request.call(fake.runtime, "POST", RELEASE_RULESET, body, "test")[0] == 200
        )
    else:
        code = "redirect_refused" if status == 302 else "protection_weakening"
        with pytest.raises(RefusedError, match=rf"^{code}$"):
            request.call(fake.runtime, "POST", RELEASE_RULESET, body, "test")
    assert any(req.url.path == RELEASE_RULESET for req in fake.requests) == allowed


@pytest.mark.parametrize("branch_status", [200, 422])
def test_new_release_environment_deploys_only_from_main(
    fake: Fake, branch_status: int
) -> None:
    fake.by_path["GET", RELEASE_ENVIRONMENT] = httpx2.Response(404, json={})
    fake.by_path["POST", RELEASE_BRANCH_POLICIES] = httpx2.Response(
        branch_status, json={}
    )
    assert request.call(fake.runtime, *PUT_RELEASE_ENVIRONMENT)[0] == branch_status
    calls = [req for req in fake.requests if "/environments/" in req.url.path]
    assert [(req.method, req.url.path) for req in calls] == [
        ("GET", RELEASE_ENVIRONMENT),
        ("PUT", RELEASE_ENVIRONMENT),
        ("POST", RELEASE_BRANCH_POLICIES),
    ]
    assert json.loads(calls[1].content) == RELEASE_ENVIRONMENT_BODY
    assert json.loads(calls[2].content) == {"name": "main", "type": "branch"}
    if branch_status == 422:
        fake.by_path["GET", RELEASE_ENVIRONMENT] = environment_with(
            branches=RELEASE_ENVIRONMENT_BODY["deployment_branch_policy"]
        )
        fake.by_path["GET", RELEASE_BRANCH_POLICIES] = httpx2.Response(
            200, json={"total_count": 0, "branch_policies": []}
        )
        fake.by_path["POST", RELEASE_BRANCH_POLICIES] = httpx2.Response(200, json={})
        assert request.call(fake.runtime, *PUT_RELEASE_ENVIRONMENT)[0] == 200


@pytest.mark.parametrize(
    "changes", [{"can_admins_bypass": True}, {"deployment_branch_policy": None}]
)
def test_release_environment_requires_custom_branches_and_no_bypass(
    changes: dict[str, object],
) -> None:
    verdict = policy.check(
        "PUT", RELEASE_ENVIRONMENT, {**RELEASE_ENVIRONMENT_BODY, **changes}
    )
    assert verdict.code == "protection_weakening"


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
        branches=RELEASE_ENVIRONMENT_BODY["deployment_branch_policy"]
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


@pytest.mark.parametrize(
    "existing",
    [
        environment_with(("User", 9)),
        environment_with(("User", 1), ("Team", 6)),
        environment_with(("Team", 1)),
        environment_with(("User", 1)),
        environment_with(("User", 1), ("Team", 5), ("User", 2)),
    ],
)
def test_environment_put_that_adds_drops_or_swaps_a_reviewer_is_refused(
    fake: Fake, existing: httpx2.Response
) -> None:
    fake.by_method["GET"] = existing
    with pytest.raises(RefusedError, match=r"^protection_weakening$"):
        put_environment(fake)
    assert "PUT" not in [r.method for r in fake.requests]


@pytest.mark.parametrize(
    "existing",
    [
        httpx2.Response(500, json={}),
        httpx2.Response(200, content=b"not json"),
        httpx2.Response(200, json={}),
        httpx2.Response(200, json={"protection_rules": 3}),
        httpx2.Response(200, json={"protection_rules": []}),
        httpx2.Response(
            200, json={"protection_rules": {}, "deployment_branch_policy": None}
        ),
        httpx2.Response(
            200, json={"protection_rules": "", "deployment_branch_policy": None}
        ),
        httpx2.Response(
            200,
            json={
                "protection_rules": [{"type": "required_reviewers", "reviewers": {}}],
                "deployment_branch_policy": None,
            },
        ),
        httpx2.Response(
            200,
            json={
                "protection_rules": [{"type": "required_reviewers", "reviewers": ""}],
                "deployment_branch_policy": None,
            },
        ),
        httpx2.Response(
            200,
            json={
                "protection_rules": [
                    {
                        "type": "required_reviewers",
                        "reviewers": [{"type": "User", "reviewer": {"id": True}}],
                    }
                ],
                "deployment_branch_policy": None,
            },
        ),
        httpx2.Response(
            200,
            json={
                "protection_rules": [
                    {
                        "type": "required_reviewers",
                        "reviewers": [{"type": "User", "reviewer": {"id": 1.0}}],
                    }
                ],
                "deployment_branch_policy": None,
            },
        ),
        httpx2.Response(
            200,
            json={
                "protection_rules": [
                    {
                        "type": "required_reviewers",
                        "reviewers": [{"type": "User", "reviewer": {"id": "1"}}],
                    }
                ],
                "deployment_branch_policy": None,
            },
        ),
        httpx2.Response(
            200,
            json={
                "protection_rules": [
                    {
                        "type": "required_reviewers",
                        "reviewers": [{"type": "User", "reviewer": {"id": None}}],
                    }
                ],
                "deployment_branch_policy": None,
            },
        ),
        httpx2.Response(200, content=b"[" * 100000),
        httpx2.Response(
            200,
            json={
                "protection_rules": [{"type": "wait_timer", "wait_timer": "soon"}],
                "deployment_branch_policy": None,
            },
        ),
        httpx2.Response(
            200,
            json={
                "protection_rules": [{"type": "wait_timer", "wait_timer": 0.5}],
                "deployment_branch_policy": None,
            },
        ),
        httpx2.Response(
            200,
            json={
                "protection_rules": [{"type": "wait_timer", "wait_timer": True}],
                "deployment_branch_policy": None,
            },
        ),
        httpx2.Response(
            200,
            json={
                "protection_rules": [{"type": "wait_timer", "wait_timer": "5"}],
                "deployment_branch_policy": None,
            },
        ),
        httpx2.Response(
            200,
            json={
                "protection_rules": [{"type": "wait_timer", "wait_timer": None}],
                "deployment_branch_policy": None,
            },
        ),
        httpx2.Response(
            200,
            content=b'{"protection_rules": [{"type": "wait_timer",'
            b' "wait_timer": 1e309}], "deployment_branch_policy": null}',
        ),
        httpx2.Response(
            200,
            json={
                "protection_rules": [{"type": "wait_timer"}],
                "deployment_branch_policy": None,
            },
        ),
        httpx2.Response(
            200,
            json={
                "protection_rules": [{"type": "required_reviewers", "reviewers": [{}]}]
            },
        ),
    ],
)
def test_environment_put_with_an_unreadable_environment_is_refused(
    fake: Fake, existing: httpx2.Response
) -> None:
    fake.by_method["GET"] = existing
    with pytest.raises(RefusedError, match=r"^environment_unreadable$"):
        put_environment(fake)
    assert "PUT" not in [r.method for r in fake.requests]


def test_environment_dry_run_makes_no_lookup(fake: Fake) -> None:
    request.call(fake.runtime, "PUT", ENVIRONMENT, ENVIRONMENT_BODY, "t", dry_run=True)
    assert fake.requests == []


def test_audit_logs_the_path_as_sent(fake: Fake) -> None:
    request.call(
        fake.runtime, "PUT", "/repos/tbhb-dev/widget/contents/README.md", {}, "test"
    )
    entries = [
        json.loads(line)
        for line in (fake.runtime.audit.directory / "calls.jsonl")
        .read_text()
        .splitlines()
    ]
    assert {e["path"] for e in entries} == {"/repos/tbhb-dev/widget/contents/README.md"}


def test_a_ruleset_create_logs_a_before_and_an_after_record(fake: Fake) -> None:
    path = "/repos/tbhb-dev/widget/rulesets"
    body: dict[str, object] = {
        "name": "main",
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [],
        "rules": [{"type": "deletion"}],
    }
    request.call(fake.runtime, "POST", path, body, "test")
    entries = [
        json.loads(line)
        for line in (fake.runtime.audit.directory / "calls.jsonl")
        .read_text()
        .splitlines()
    ]
    assert next(e["decision"] for e in entries) == "allow"
    assert {e["path"] for e in entries} == {path}
    assert len(entries) == 2
    assert fake.requests[-1].method == "POST"
    assert fake.requests[-1].url.path == path


def test_key_is_not_read_without_the_marker(fake: Fake) -> None:
    fake.runtime.marker.unlink()
    with pytest.raises(RefusedError, match=r"^credential_unavailable$"):
        request.call(fake.runtime, "GET", "/repos/tbhb-dev/widget", None, "test")
    assert fake.reads == fake.requests == fake.stores == []
    records = [
        json.loads(line)
        for line in (fake.runtime.audit.directory / "calls.jsonl")
        .read_text()
        .splitlines()
    ]
    assert [(e["phase"], e["decision"], e["code"]) for e in records] == [
        ("before", "allow", "allowed"),
        ("after", "allow", "credential_unavailable"),
    ]


def test_key_is_read_with_the_marker(fake: Fake) -> None:
    status, _ = request.call(
        fake.runtime, "GET", "/repos/tbhb-dev/widget", None, "test"
    )
    assert status == 200
    assert fake.reads


def test_marker_must_be_a_regular_file_of_this_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target"
    target.touch()
    link = tmp_path / "link"
    link.symlink_to(target)
    assert not request.enabled(link)
    assert not request.enabled(tmp_path)
    assert request.enabled(target)
    monkeypatch.setattr(os, "getuid", lambda: target.stat().st_uid + 1)
    assert not request.enabled(target)


def test_archive_request_audit_and_protected_refusal(fake: Fake) -> None:
    archive = {"archived": True}
    assert request.call(
        fake.runtime, "PATCH", "/repos/tbhb-dev/gadget", archive, "archive-decision"
    ) == (200, '{"ok":true}')
    assert fake.requests[-1].content == b'{"archived":true}'
    entries = [
        json.loads(line)
        for line in (fake.runtime.audit.directory / "calls.jsonl")
        .read_text()
        .splitlines()
    ]
    assert [(e["phase"], e["decision"], e["reason"]) for e in entries] == [
        ("before", "allow", "archive-decision"),
        ("after", "allow", "archive-decision"),
    ]
    guarded = replace(
        fake.runtime,
        settings=replace(
            fake.runtime.settings, protected=frozenset({"tbhb-dev/gadget"})
        ),
    )
    fake.reads.clear()
    fake.requests.clear()
    for dry_run in (False, True):
        with pytest.raises(RefusedError, match=r"^repository_removal$"):
            request.call(
                guarded,
                "PATCH",
                "/repos/tbhb-dev/gadget",
                archive,
                "archive-decision",
                dry_run=dry_run,
            )
    assert fake.reads == fake.requests == []


def test_graphql_request_scope_and_audit(fake: Fake) -> None:
    body = {
        "query": 'mutation C { createProjectV2(input: {title: "W"}) { id } }',
        "variables": {"o": "O_1"},
    }
    decision = policy.check("POST", "/graphql", body)
    assert request.scope(decision, "POST") == (
        "tbhb-dev",
        {"organization_projects": "write"},
    )
    assert request.call(fake.runtime, "POST", "/graphql", body, "create-work") == (
        200,
        '{"ok":true}',
    )
    assert fake.requests[-1].url.path == "/graphql"
    log = fake.runtime.audit.directory / "calls.jsonl"
    assert [
        (e["phase"], e["decision"], e["reason"])
        for e in map(json.loads, log.read_text().splitlines())
    ] == [
        ("before", "allow", "create-work"),
        ("after", "allow", "create-work"),
    ]
    fake.reads.clear()
    fake.requests.clear()
    with pytest.raises(RefusedError, match=r"^project_deletion$"):
        request.call(
            fake.runtime,
            "POST",
            "/graphql",
            {"query": 'mutation D { deleteProjectV2(input: {id: "P_1"}) { id } }'},
            "del",
        )
    assert fake.reads == fake.requests == []
