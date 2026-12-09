"""Agent config credential references, signing keys and the Apps."""

import copy
import dataclasses
from typing import cast

import pytest

from tbhbdev.config import agent as config
from tbhbdev.config import model
from tbhbdev.support.model import Invalid
from tbhbdev.testing.builders.agent_table import (
    GH_REFERENCE,
    GOOD,
    GOOD_ACCOUNT,
    PATHS,
    REFERENCE,
    edited,
    gh_only,
)
lazy from tbhbdev.support.json import Json

REFERENCE_KEYS = [
    f.name for f in dataclasses.fields(model.Credentials) if f.name != "account"
]


def refused(table: Json) -> str:
    with pytest.raises(Invalid) as caught:
        config.parse(table)
    return str(caught.value)


def test_reference_parts_may_hold_dots_underscores_and_hyphens() -> None:
    reference = "v-1/i.t_2/F-3.x"
    table = edited("claude", "profiles", "primary", "token", value=reference)
    assert config.parse(table).claude.profiles[0].token == reference


def test_reviews_app_references_are_parsed() -> None:
    parsed = config.parse(GOOD)
    assert (
        parsed.credentials[0].reviews_app_client_id
        == GOOD_ACCOUNT["reviews_app_client_id"]
    )
    assert parsed.credentials[0].reviews_app_pem == GOOD_ACCOUNT["reviews_app_pem"]


def test_reviews_app_references_are_optional() -> None:
    table = copy.deepcopy(GOOD)
    accounts = cast("Json", table["credentials"])
    account = cast("Json", accounts["agent"])
    for key in ("reviews_app_client_id", "reviews_app_pem"):
        del account[key]
    parsed = config.parse(table)
    assert parsed.credentials[0].reviews_app_client_id is None
    assert parsed.credentials[0].reviews_app_pem is None


@pytest.mark.parametrize("present", ["reviews_app_client_id", "reviews_app_pem"])
def test_partial_reviews_app_configuration_is_refused(present: str) -> None:
    table = copy.deepcopy(GOOD)
    accounts = cast("Json", table["credentials"])
    account = cast("Json", accounts["agent"])
    for key in ("reviews_app_client_id", "reviews_app_pem"):
        if key != present:
            del account[key]
    missing = (
        "reviews_app_pem"
        if present == "reviews_app_client_id"
        else "reviews_app_client_id"
    )
    assert refused(table) == f"[agent.credentials.agent] {missing} is required"


@pytest.mark.parametrize("item", ["item", "abcdefghijklmnopqrstuvwxyz"])
@pytest.mark.parametrize("label", ["private key", "private_key", "k", "private  key"])
def test_signing_accepts_openssh_reference(item: str, label: str) -> None:
    reference = f"vault/{item}/{label}?ssh-format=openssh"
    table = edited("credentials", "agent", "signing", value=reference)
    assert config.parse(table).credentials[0].signing == reference


@pytest.mark.parametrize(
    "field",
    [
        "private key?ssh-format=pkcs8",
        "private key?attribute=otp",
        "private key?ssh-format=openssh&x=1",
        "private key?",
        " private key?ssh-format=openssh",
        "private key ?ssh-format=openssh",
        "private/key?ssh-format=openssh",
        "..?ssh-format=openssh",
        "private..key?ssh-format=openssh",
        "private\tkey?ssh-format=openssh",
        "private\nkey?ssh-format=openssh",
        "private\x00key?ssh-format=openssh",
        "private\x7fkey?ssh-format=openssh",
        "private key?ssh-format=openssh?ssh-format=openssh",
    ],
)
def test_signing_refuses_other_extensions(field: str) -> None:
    table = edited("credentials", "agent", "signing", value=f"vault/item/{field}")
    assert REFERENCE in refused(table)


@pytest.mark.parametrize("key", [k for k in REFERENCE_KEYS if k != "signing"])
@pytest.mark.parametrize("field", ["key", "private key"])
def test_other_credentials_refuse_openssh_query(key: str, field: str) -> None:
    table = edited(
        "credentials", "agent", key, value=f"vault/item/{field}?ssh-format=openssh"
    )
    assert REFERENCE in refused(table)


@pytest.mark.parametrize("key", ["token"])
def test_claude_references_refuse_openssh_query(key: str) -> None:
    table = edited(
        "claude",
        "profiles",
        "primary",
        key,
        value="vault/item/key?ssh-format=openssh",
    )
    assert REFERENCE in refused(table)


def test_github_credential_is_optional() -> None:
    assert config.parse(GOOD).credentials[0].gh is None
    assert config.parse(gh_only()).credentials[0].gh == GH_REFERENCE


@pytest.mark.parametrize("value", ["/example/key", "/key with spaces"])
def test_signing_accepts_absolute_key_path(value: str) -> None:
    table = edited("credentials", "agent", "signing", value=value)
    assert config.parse(table).credentials[0].signing == value


@pytest.mark.parametrize("value", ["./key", "key", "../key", "/a/../key", "/key\x00"])
def test_signing_refuses_unsafe_key_path(value: str) -> None:
    table = edited("credentials", "agent", "signing", value=value)
    assert (PATHS if value.startswith("/") else REFERENCE) in refused(table)


def test_pull_requests_app_references_are_optional() -> None:
    table = edited("credentials", "agent", "pull_requests_app_client_id")
    account = cast("Json", cast("Json", table["credentials"])["agent"])
    del account["pull_requests_app_pem"]
    parsed = config.parse(table).credentials[0]
    assert parsed.pull_requests_app_client_id is None
    assert parsed.pull_requests_app_pem is None
    assert config.parse(GOOD).credentials[0].pull_requests_app_pem == (
        "example-vault/example-pr/private_key"
    )


@pytest.mark.parametrize(
    ("present", "missing"),
    [
        ("pull_requests_app_pem", "pull_requests_app_client_id"),
        ("pull_requests_app_client_id", "pull_requests_app_pem"),
    ],
)
def test_partial_pull_requests_app_configuration_is_refused(
    present: str, missing: str
) -> None:
    assert present in GOOD_ACCOUNT
    table = edited("credentials", "agent", missing)
    assert refused(table) == f"[agent.credentials.agent] {missing} is required"


def test_gh_with_the_pull_requests_app_is_refused() -> None:
    table = edited("credentials", "agent", "gh", value=GH_REFERENCE)
    assert refused(table) == (
        "[agent.credentials.agent] gh must not be set with the pull_requests_app keys"
    )
    assert config.parse(gh_only()).credentials[0].pull_requests_app_pem is None


def test_issues_app_references_are_optional() -> None:
    cred = config.parse(GOOD).credentials[0]
    assert (cred.issues_app_client_id, cred.issues_app_pem) == (None, None)
    table = edited("credentials", "agent", "issues_app_client_id", value="v/i/c")
    account = cast("Json", cast("Json", table["credentials"])["agent"])
    account["issues_app_pem"] = "v/i/p"
    cred = config.parse(table).credentials[0]
    assert (cred.issues_app_client_id, cred.issues_app_pem) == ("v/i/c", "v/i/p")


@pytest.mark.parametrize(
    ("present", "missing"),
    [
        ("issues_app_client_id", "issues_app_pem"),
        ("issues_app_pem", "issues_app_client_id"),
    ],
)
def test_partial_issues_app_configuration_is_refused(
    present: str, missing: str
) -> None:
    table = edited("credentials", "agent", present, value="v/i/ref")
    assert refused(table) == f"[agent.credentials.agent] {missing} is required"


def test_requests_app_references_are_a_pair() -> None:
    cred = config.parse(GOOD).credentials[0]
    assert (cred.requests_app_client_id, cred.requests_app_pem) == (None, None)
    table = edited("credentials", "agent", "requests_app_client_id", value="v/r/c")
    assert refused(table) == "[agent.credentials.agent] requests_app_pem is required"
    account = cast("Json", cast("Json", table["credentials"])["agent"])
    account["requests_app_pem"] = "v/r/p"
    cred = config.parse(table).credentials[0]
    assert (cred.requests_app_client_id, cred.requests_app_pem) == ("v/r/c", "v/r/p")
