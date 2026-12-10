"""Environment, variable, and secret commands with stubbed GitHub calls."""

import base64
import json
from dataclasses import replace

import httpx2
import pytest
from unit.admin.test_request import Fake
from unit.admin.test_request import fake as admin_fake

from tbhbdev.admin import command as admin

fake = admin_fake
REPO = "tbhb-dev/widget"
BASE = f"/repos/{REPO}"
ENVIRONMENT = f"{BASE}/environments/release"
SECRET = "hunter2-plaintext"  # noqa: S105  # Stub value.
REFERENCE = "op://vault/item/field"
PUBLIC_KEY = base64.b64encode(bytes(range(1, 33))).decode()


def api_calls(fake: Fake) -> list[tuple[str, str]]:
    return [
        (req.method, req.url.path)
        for req in fake.requests
        if not req.url.path.endswith(("/installation", "/access_tokens"))
    ]


def run(fake: Fake, *argv: str) -> int:
    return admin.main(argv, "admin", runtime=fake.runtime)


def test_environment_is_created_with_one_put(fake: Fake) -> None:
    release = "/repos/tbhb-dev/tbhbdev/environments/go-module-release"
    fake.by_method["GET"] = httpx2.Response(404, json={})
    assert run(fake, "environment", "tbhb-dev/tbhbdev", "go-module-release") == 0
    assert api_calls(fake) == [
        ("GET", release),
        ("PUT", release),
        ("POST", f"{release}/deployment-branch-policies"),
    ]


def test_environment_refuses_unprotected_names(fake: Fake) -> None:
    assert run(fake, "environment", REPO, "scratch") == 3
    assert fake.requests == []


@pytest.mark.parametrize(
    ("env", "base"),
    [(None, f"{BASE}/actions/variables"), ("release", f"{ENVIRONMENT}/variables")],
)
@pytest.mark.parametrize("exists", [True, False])
def test_variable_updates_or_creates(
    fake: Fake, env: str | None, base: str, *, exists: bool
) -> None:
    fake.by_method["PATCH"] = httpx2.Response(204 if exists else 404, json={})
    fake.by_method["POST"] = httpx2.Response(201, json={})
    argv = ["variable", REPO, "NAME", "value", *(["--env", env] if env else [])]
    assert run(fake, *argv) == 0
    expected = [("PATCH", f"{base}/NAME")]
    assert api_calls(fake) == expected + ([] if exists else [("POST", base)])
    sent = json.loads(fake.requests[-1].content)
    assert sent == {"name": "NAME", "value": "value"}


@pytest.fixture
def seal_fake(fake: Fake) -> Fake:
    class Reader:
        def read(self, ref: str, /) -> str:
            return SECRET if ref == REFERENCE else fake.key

    env = replace(fake.runtime.env, store=Reader)
    fake.runtime = replace(fake.runtime, env=env)
    fake.by_path[("GET", f"{ENVIRONMENT}/secrets/public-key")] = httpx2.Response(
        200, json={"key_id": "k1", "key": PUBLIC_KEY}
    )
    fake.by_method["PUT"] = httpx2.Response(201, json={})
    return fake


def test_secret_is_sealed_and_never_printed(
    seal_fake: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["env-secret", REPO, "release", "TOKEN", "--from", REFERENCE]
    assert run(seal_fake, *argv) == 0
    secrets_path = f"{ENVIRONMENT}/secrets"
    assert api_calls(seal_fake) == [
        ("GET", f"{secrets_path}/public-key"),
        ("PUT", f"{secrets_path}/TOKEN"),
    ]
    sent = json.loads(seal_fake.requests[-1].content)
    assert sent["key_id"] == "k1"
    assert len(base64.b64decode(sent["encrypted_value"])) == 32 + 16 + len(SECRET)
    captured = capsys.readouterr()
    logs = (seal_fake.runtime.audit.directory / "calls.jsonl").read_text()
    for text in (captured.out, captured.err, logs):
        assert SECRET not in text
    assert all(SECRET.encode() not in req.content for req in seal_fake.requests)


@pytest.mark.parametrize("source", ["field", "op://vault/item", "op://v/i/f g"])
def test_secret_refuses_a_bad_reference(seal_fake: Fake, source: str) -> None:
    argv = ["env-secret", REPO, "release", "TOKEN", "--from", source]
    assert run(seal_fake, *argv) == 3
    assert seal_fake.requests == []


def test_failed_put_reports_status_only(
    seal_fake: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    seal_fake.by_method["PUT"] = httpx2.Response(422, json={"message": SECRET})
    argv = ["env-secret", REPO, "release", "TOKEN", "--from", REFERENCE]
    assert run(seal_fake, *argv) == 3
    assert capsys.readouterr().err == "request_failed (HTTP 422)\n"
