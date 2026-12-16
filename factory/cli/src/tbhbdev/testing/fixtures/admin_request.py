# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Fake GitHub and Connect fixtures for administrative request tests."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import httpx2
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from tbhbdev import secrets
from tbhbdev.admin import request
from tbhbdev.admin.audit import Audit
from tbhbdev.gh_app import runtime as gh_app_runtime
from tbhbdev.testing.files import read_jsonl

if TYPE_CHECKING:
    from pathlib import Path

TOKEN = "fake-installation-value"  # noqa: S105  # Stub credential.


@dataclass
class Fake:
    """In-memory administrative request runtime with recorded secret reads and HTTP."""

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


def _assert_before_record(tmp_path: Path, req: httpx2.Request) -> None:
    # The durable before record must exist before even installation lookup.
    if req.url.path.endswith(("/installation", "/access_tokens")):
        return
    entries = read_jsonl(tmp_path / "audit/calls.jsonl")
    assert any(e["phase"] == "before" and e["method"] == req.method for e in entries)


class _Reader:
    def __init__(self, fake_state: Fake) -> None:
        self._fake = fake_state

    def read(self, ref: str, /) -> str:
        self._fake.reads.append(ref)
        if self._fake.failure == "store":
            raise secrets.SecretsError(TOKEN)
        return "" if self._fake.failure == "empty" else self._fake.key


def _handle_transport(
    fake_state: Fake, tmp_path: Path, req: httpx2.Request
) -> httpx2.Response:
    fake_state.requests.append(req)
    _assert_before_record(tmp_path, req)
    if fake_state.failure == "network":
        raise httpx2.ReadError(TOKEN)
    if req.url.path.endswith("/installation"):
        return httpx2.Response(200, json={"id": 7})
    if req.url.path.endswith("/access_tokens"):
        if fake_state.failure == "token":
            return httpx2.Response(422, json={"message": f"{TOKEN} {fake_state.key}"})
        return httpx2.Response(
            201, json={"token": TOKEN, "expires_at": "2030-01-01T00:00:00Z"}
        )
    if fake_state.failure == "call":
        raise httpx2.ReadError(TOKEN)
    return fake_state.by_path.get(
        (req.method, req.url.path),
        fake_state.by_method.get(req.method, fake_state.reply),
    )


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
    (tmp_path / "enabled").touch()

    def open_store() -> _Reader:
        result.stores.append(1)
        return _Reader(result)

    env = gh_app_runtime.Env(
        tmp_path,
        lambda: 1800000000,
        open_store,
        gh_app_runtime.run_openssl,
        httpx2.MockTransport(lambda req: _handle_transport(result, tmp_path, req)),
    )
    runtime = request.Runtime(
        Audit(tmp_path / "audit"), env, tmp_path / "enabled", settings
    )
    result = Fake(runtime, key, reads, requests)
    return result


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
