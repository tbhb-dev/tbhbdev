"""Tests for tbhbdev.secrets, against fake Connect APIs on 127.0.0.1.

The Connect token tests are in test_secrets_token.py.
"""

import dataclasses
import functools
import gc
import json
import socket
import subprocess
import traceback
from typing import TYPE_CHECKING, override
lazy from pathlib import Path

import httpx
import pytest
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa, x25519
from onepasswordconnectsdk.client import Client

from tbhbdev import secrets, secrets_connect
from tbhbdev.agent import credentials
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import build_settings, run_request

if TYPE_CHECKING:
    from collections.abc import Callable

    from onepasswordconnectsdk.config import ClientConfig
    from pytest_mock import MockerFixture

    from tbhbdev.support.json import Json
    from tbhbdev.testing.fakes.connect import FakeConnect
    from tbhbdev.testing.fakes.plugins import Installed

VALUE = "plain-value-never-shown"
# A tailnet suffix, which no URL may carry into a message.
SUFFIX = "example.ts.net"


def closed_url() -> str:
    """A loopback URL nothing listens on, so connecting is refused."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return f"http://127.0.0.1:{port}"


@pytest.fixture
def fake(connect: Callable[[], FakeConnect]) -> FakeConnect:
    """One Connect API with an `ops` vault holding a `db` item."""
    server = connect()
    ops = server.vault("ops")
    server.vault("spare")
    server.item(ops, "db", password=VALUE, user="admin")
    return server


def store(fake: FakeConnect) -> secrets.Store:
    return secrets.Store(secrets.Connect(fake.token, [fake.url]))


# References and configuration.


@pytest.mark.parametrize(
    ("ref", "parts"),
    [
        ("ops/db/password", ("ops", "db", "password")),
        ("op://ops/db/password", ("ops", "db", "password")),
    ],
)
def test_parse_ref_takes_both_forms(ref: str, parts: tuple[str, str, str]) -> None:
    assert secrets.parse_ref(ref) == parts


@pytest.mark.parametrize(
    "ref", ["ops/db", "ops/db/section/password", "ops//password", "op://", ""]
)
def test_parse_ref_rejects_other_shapes(ref: str) -> None:
    with pytest.raises(secrets.SecretsError, match="not a vault/item/field"):
        secrets.parse_ref(ref)


def test_endpoints_come_from_the_user_config(
    config: Callable[[list[str]], None],
) -> None:
    config(["https://connect-a.example.ts.net", "https://connect-b.example.ts.net"])
    assert secrets.endpoints() == [
        "https://connect-a.example.ts.net",
        "https://connect-b.example.ts.net",
    ]


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (None, "doesn't exist; create it and set [connect] endpoints"),
        ("[connect\n", "cannot parse "),
        ("", "sets no [connect] endpoints"),
        ("connect = 1\n", "sets no [connect] endpoints"),
        ("[connect]\nendpoints = []\n", "[connect] endpoints must be a non-empty"),
        ('[connect]\nendpoints = "https://a"\n', "endpoints must be a non-empty"),
    ],
)
def test_endpoints_rejects_a_bad_config(
    config_file: Path, text: str | None, error: str
) -> None:
    if text is not None:
        config_file.write_text(text)
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.endpoints()
    assert str(config_file) in str(caught.value)
    assert error in str(caught.value)
    assert str(caught.value).endswith(
        ". Use the operator's host tooling to set up this host's config."
    )


def test_the_missing_endpoints_point_at_host_tooling(config_file: Path) -> None:
    config_file.write_text('[connect]\nserver_hosts = ["nas-a"]\n')
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.endpoints()
    assert str(caught.value) == (
        f"{config_file} sets no [connect] endpoints. "
        "Use the operator's host tooling to set up this host's config."
    )


def test_a_plugin_config_is_not_read(installed: Installed) -> None:
    installed.stub("stub", files={"secrets.toml": '[connect]\nendpoints = ["x"]\n'})
    with pytest.raises(secrets.SecretsError, match="doesn't exist"):
        secrets.endpoints()


# Failover.


@pytest.mark.parametrize("status", [500, 503])
def test_failover_skips_a_5xx_and_a_refused_endpoint(
    connect: Callable[[], FakeConnect], fake: FakeConnect, status: int
) -> None:
    broken = connect()
    broken.status = status
    backend = secrets.Connect(fake.token, [broken.url, closed_url(), fake.url])
    assert secrets.Store(backend).read("ops/db/password") == VALUE
    assert broken.requests == [("GET", "/v1/vaults")]
    # The endpoint that answered is tried first from then on.
    assert secrets.Store(backend).read("ops/db/user") == "admin"
    assert broken.requests == [("GET", "/v1/vaults")]


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_a_4xx_is_final(
    connect: Callable[[], FakeConnect], fake: FakeConnect, status: int
) -> None:
    refusing = connect()
    refusing.status = status
    backend = secrets.Connect(fake.token, [refusing.url, fake.url])
    with pytest.raises(secrets.SecretsError, match=f"HTTP {status}"):
        backend.vaults()
    assert fake.requests == []


def test_no_endpoint_answering_fails(connect: Callable[[], FakeConnect]) -> None:
    down = connect()
    down.status = 502
    backend = secrets.Connect(down.token, [closed_url(), down.url])
    with pytest.raises(secrets.SecretsError, match="no Connect endpoint answered"):
        backend.vaults()


# The endpoint that fails_at makes fail before it sends a request.
FIRST = f"https://nas-a.{SUFFIX}"
POSTED = ("POST", "/v1/vaults/v1/items")


def fail_at(mocker: MockerFixture, error: type[Exception]) -> None:
    """Make every request to FIRST raise `error`."""

    class Failing(Client):
        @override
        def build_request(
            self, method: str, path: str, body: object = None
        ) -> httpx.Response:
            if self.url == FIRST:
                message = "fake"
                raise error(message)
            return super().build_request(method, path, body)

    mocker.patch.object(
        secrets_connect.connect_client, "Client", autospec=True, side_effect=Failing
    )


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout])
def test_a_post_moves_on_when_it_cant_connect(
    mocker: MockerFixture, fake: FakeConnect, error: type[Exception]
) -> None:
    fail_at(mocker, error)
    backend = secrets.Connect(fake.token, [FIRST, fake.url])
    assert backend.create("v1", {"title": "x"})["title"] == "x"
    assert fake.requests == [POSTED]


@pytest.mark.parametrize(
    "error",
    [
        httpx.ReadTimeout,
        httpx.WriteTimeout,
        httpx.ReadError,
        httpx.WriteError,
        httpx.RemoteProtocolError,
    ],
)
def test_a_post_an_endpoint_may_have_done_is_final(
    mocker: MockerFixture,
    fake: FakeConnect,
    error: type[Exception],
) -> None:
    fail_at(mocker, error)
    backend = secrets.Connect(fake.token, [FIRST, fake.url])
    with pytest.raises(secrets.SecretsError) as caught:
        backend.create("v1", {"title": "x"})
    assert str(caught.value) == (
        f"Connect may have done POST /v1/vaults/v1/items: {error.__name__}"
    )
    assert fake.requests == []


def test_a_post_with_a_5xx_is_final(
    connect: Callable[[], FakeConnect], fake: FakeConnect
) -> None:
    broken = connect()
    broken.status = 500
    backend = secrets.Connect(fake.token, [broken.url, fake.url])
    with pytest.raises(secrets.SecretsError) as caught:
        backend.create("v1", {"title": "x"})
    assert str(caught.value) == "Connect failed POST /v1/vaults/v1/items: HTTP 500"
    assert broken.requests == [POSTED]
    assert fake.requests == []


def first_fails(
    how: str, mocker: MockerFixture, connect: Callable[[], FakeConnect]
) -> str:
    """The URL of an endpoint that times out reading or answers HTTP 503."""
    if how == "timeout":
        fail_at(mocker, httpx.ReadTimeout)
        return FIRST
    broken = connect()
    broken.status = 503
    return broken.url


@pytest.mark.parametrize("how", ["timeout", "5xx"])
def test_a_put_or_delete_moves_on_when_an_endpoint_may_have_done_it(
    mocker: MockerFixture,
    connect: Callable[[], FakeConnect],
    fake: FakeConnect,
    how: str,
) -> None:
    first = first_fails(how, mocker, connect)
    backend = secrets.Connect(fake.token, [first, fake.url])
    assert backend.update("v1", "i1", {"title": "x"})["title"] == "x"
    backend.delete("v1", "i1")
    assert fake.requests == [
        ("PUT", "/v1/vaults/v1/items/i1"),
        ("DELETE", "/v1/vaults/v1/items/i1"),
    ]
    assert fake.items["v1"] == {}


@pytest.mark.parametrize("how", ["timeout", "5xx"])
def test_a_delete_that_finds_nothing_after_moving_on_has_succeeded(
    mocker: MockerFixture,
    connect: Callable[[], FakeConnect],
    fake: FakeConnect,
    how: str,
) -> None:
    first = first_fails(how, mocker, connect)
    backend = secrets.Connect(fake.token, [first, fake.url])
    backend.delete("v1", "i9")
    assert fake.requests == [("DELETE", "/v1/vaults/v1/items/i9")]


def test_a_delete_that_finds_nothing_after_a_refused_connection_fails(
    fake: FakeConnect,
) -> None:
    backend = secrets.Connect(fake.token, [closed_url(), fake.url])
    with pytest.raises(secrets.SecretsError) as caught:
        backend.delete("v1", "i9")
    assert (
        str(caught.value) == "Connect refused DELETE /v1/vaults/v1/items/i9: HTTP 404"
    )


@pytest.mark.parametrize(
    ("call", "sent", "status"),
    [
        (
            functools.partial(
                secrets.Connect.update, vault_id="v1", item_id="i9", item={}
            ),
            "PUT /v1/vaults/v1/items/i9",
            404,
        ),
        (
            functools.partial(secrets.Connect.delete, vault_id="v9", item_id="i1"),
            "DELETE /v1/vaults/v9/items/i1",
            403,
        ),
    ],
)
def test_only_a_delete_that_finds_nothing_after_moving_on_succeeds(
    connect: Callable[[], FakeConnect],
    fake: FakeConnect,
    call: Callable[[secrets.Connect], object],
    sent: str,
    status: int,
) -> None:
    broken = connect()
    broken.status = 503
    with pytest.raises(secrets.SecretsError) as caught:
        call(secrets.Connect(fake.token, [broken.url, fake.url]))
    assert str(caught.value) == f"Connect refused {sent}: HTTP {status}"


@pytest.mark.parametrize(
    ("call", "sent"),
    [
        (
            functools.partial(secrets.Connect.items, vault_id="v1"),
            "GET /v1/vaults/v1/items",
        ),
        (
            functools.partial(secrets.Connect.item, vault_id="v1", item_id="i1"),
            "GET /v1/vaults/v1/items/i1",
        ),
        (
            functools.partial(
                secrets.Connect.create, vault_id="v1", item={"title": "x"}
            ),
            "POST /v1/vaults/v1/items",
        ),
        (
            functools.partial(
                secrets.Connect.update, vault_id="v1", item_id="i1", item={"title": "x"}
            ),
            "PUT /v1/vaults/v1/items/i1",
        ),
        (
            functools.partial(secrets.Connect.delete, vault_id="v1", item_id="i1"),
            "DELETE /v1/vaults/v1/items/i1",
        ),
    ],
)
def test_a_refusal_names_the_request(
    fake: FakeConnect, call: Callable[[secrets.Connect], object], sent: str
) -> None:
    fake.status = 404
    with pytest.raises(secrets.SecretsError) as caught:
        call(secrets.Connect(fake.token, [fake.url]))
    assert str(caught.value) == f"Connect refused {sent}: HTTP 404"


@pytest.mark.parametrize(
    ("raw", "call", "error"),
    [
        (
            b"<html>",
            secrets.Connect.vaults,
            "Connect sent an unexpected response to GET /v1/vaults",
        ),
        (b"{}", secrets.Connect.vaults, "Connect sent an unexpected response"),
        (
            b"[]",
            functools.partial(secrets.Connect.item, vault_id="v1", item_id="i1"),
            "Connect sent an unexpected response",
        ),
    ],
)
def test_an_unexpected_answer_fails(
    fake: FakeConnect, raw: bytes, call: Callable[[secrets.Connect], object], error: str
) -> None:
    fake.raw = raw
    backend = secrets.Connect(fake.token, [fake.url])
    with pytest.raises(secrets.SecretsError) as caught:
        call(backend)
    assert str(caught.value) == error


def test_each_client_has_the_timeout(fake: FakeConnect, mocker: MockerFixture) -> None:
    made: list[Client] = []

    class Recording(Client):
        def __init__(
            self, url: str, token: str, config: ClientConfig | None = None
        ) -> None:
            super().__init__(url, token, config)
            made.append(self)

    mocker.patch.object(
        secrets_connect.connect_client, "Client", autospec=True, side_effect=Recording
    )
    secrets.Connect(fake.token, [fake.url]).vaults()
    assert [client.session.timeout for client in made] == [secrets_connect.TIMEOUT]


def test_connect_repr_leaves_out_the_token(fake: FakeConnect) -> None:
    assert fake.token not in repr(secrets.Connect(fake.token, [fake.url]))


def assert_url_unseen(
    caught: pytest.ExceptionInfo[secrets.SecretsError],
    backend: secrets.Connect,
    capfd: pytest.CaptureFixture[str],
) -> None:
    """The suffix is in no message, traceback, repr or output."""
    shown = "".join(traceback.format_exception(caught.value))
    captured = capfd.readouterr()
    for text in (str(caught.value), shown, repr(backend), captured.out, captured.err):
        assert SUFFIX not in text
    assert repr(backend) == "Connect(endpoints=1)"


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(
    ("url", "kind"),
    [
        # httpx refuses the URL when it builds the client, and names its host.
        (f"https://[nas-a.{SUFFIX}]", "InvalidURL"),
        # idna refuses the host when httpx builds the request.
        (f"https://xn--zz.{SUFFIX}", "IDNAError"),
    ],
)
def test_a_url_that_cant_be_sent_stays_out_of_the_error(
    capfd: pytest.CaptureFixture[str], url: str, kind: str
) -> None:
    backend = secrets.Connect("a-token", [url])
    with pytest.raises(secrets.SecretsError) as caught:
        backend.vaults()
    assert str(caught.value) == f"Connect can't send GET /v1/vaults: {kind}"
    assert_url_unseen(caught, backend, capfd)
    # A half-made client would fail as it's deleted, here.
    del caught, backend
    gc.collect()


@pytest.mark.parametrize(
    "error",
    [httpx.DecodingError, httpx.TooManyRedirects, httpx.InvalidURL, httpx.StreamError],
)
def test_any_other_httpx_error_is_final_and_hides_the_url(
    capfd: pytest.CaptureFixture[str],
    mocker: MockerFixture,
    error: type[Exception],
) -> None:
    class Failing(Client):
        @override
        def build_request(
            self, method: str, path: str, body: object = None
        ) -> httpx.Response:
            del method, path, body
            message = f"cannot reach {self.url}"
            raise error(message)

    mocker.patch.object(
        secrets_connect.connect_client, "Client", autospec=True, side_effect=Failing
    )
    backend = secrets.Connect("a-token", [f"https://nas-a.{SUFFIX}"])
    with pytest.raises(secrets.SecretsError) as caught:
        backend.item("v1", "i1")
    assert str(caught.value) == (
        f"Connect can't send GET /v1/vaults/v1/items/i1: {error.__name__}"
    )
    assert_url_unseen(caught, backend, capfd)


# Reading and getting.


@pytest.mark.parametrize(
    "ref", ["ops/db/password", "op://ops/db/password", "v1/i1/f0", "op://v1/db/f0"]
)
def test_read_by_name_or_id(fake: FakeConnect, ref: str) -> None:
    assert store(fake).read(ref) == VALUE


def test_read_a_field_without_a_value_is_empty(fake: FakeConnect) -> None:
    fields = fake.items["v1"]["i1"]["fields"]
    assert isinstance(fields, list)
    fields.append({"id": "f9", "label": "empty", "type": "STRING"})
    assert store(fake).read("ops/db/empty") == ""


def test_read_an_item_without_fields_fails(fake: FakeConnect) -> None:
    del fake.items["v1"]["i1"]["fields"]
    with pytest.raises(secrets.SecretsError, match="no field 'password'"):
        store(fake).read("ops/db/password")


@pytest.mark.parametrize(
    ("ref", "error"),
    [
        ("nope/db/password", "no vault 'nope'"),
        ("ops/nope/password", "no item 'nope' in vault 'ops'"),
        ("ops/db/nope", "no field 'nope' in item 'db'"),
    ],
)
def test_read_something_missing_fails(fake: FakeConnect, ref: str, error: str) -> None:
    with pytest.raises(secrets.SecretsError, match=error) as caught:
        store(fake).read(ref)
    assert VALUE not in str(caught.value)


def test_read_an_ambiguous_title_fails(fake: FakeConnect) -> None:
    fake.item("v1", "db", password="other")  # noqa: S106
    with pytest.raises(secrets.SecretsError, match="more than one item 'db'"):
        store(fake).read("ops/db/password")


def test_module_read_uses_the_keychain_token_and_config(
    fake: FakeConnect,
    config: Callable[[list[str]], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config([fake.url])
    monkeypatch.setenv(secrets.TEST_TOKEN_ENV, fake.token)
    assert secrets.read("ops/db/password") == VALUE


def test_get_returns_metadata_and_fields_without_values_in_repr(
    fake: FakeConnect,
) -> None:
    item = store(fake).get("ops", "db")
    assert (item.id, item.title, item.category, item.vault_id, item.vault) == (
        "i1",
        "db",
        "LOGIN",
        "v1",
        "ops",
    )
    assert [(f.id, f.label, f.type, f.value) for f in item.fields] == [
        ("f0", "password", "CONCEALED", VALUE),
        ("f1", "user", "CONCEALED", "admin"),
    ]
    assert VALUE not in repr(item)


def test_list_items_in_one_vault_or_all(fake: FakeConnect) -> None:
    fake.item("v2", "spare-key", key="k")
    one = store(fake).list_items("ops")
    assert [(s.vault, s.title) for s in one] == [("ops", "db")]
    every = store(fake).list_items()
    assert [(s.vault, s.title, s.id) for s in every] == [
        ("ops", "db", "i1"),
        ("spare", "spare-key", "i2"),
    ]


# Writing.


def test_create_makes_a_secure_note_of_concealed_fields(fake: FakeConnect) -> None:
    item = store(fake).create("spare", "api", {"key": "k1", "secret": "k2"})
    stored = fake.items["v2"][item.id]
    assert stored["category"] == "SECURE_NOTE"
    assert stored["vault"] == {"id": "v2"}
    assert stored["fields"] == [
        {"label": "key", "value": "k1", "type": "CONCEALED"},
        {"label": "secret", "value": "k2", "type": "CONCEALED"},
    ]
    assert (item.vault_id, item.vault) == ("v2", "spare")


def test_create_refuses_a_title_the_vault_has(fake: FakeConnect) -> None:
    with pytest.raises(secrets.SecretsError, match="vault 'ops' already has an item"):
        store(fake).create("ops", "db", {"x": "y"})


def test_edit_sets_existing_fields_adds_new_ones_and_keeps_the_rest(
    fake: FakeConnect,
) -> None:
    fake.items["v1"]["i1"]["urls"] = [{"href": "https://db"}]
    item = store(fake).edit("ops", "db", {"password": "new", "port": "5432"})
    assert (item.vault_id, item.vault) == ("v1", "ops")
    stored = fake.items["v1"]["i1"]
    assert stored["urls"] == [{"href": "https://db"}]
    assert stored["fields"] == [
        {"id": "f0", "label": "password", "type": "CONCEALED", "value": "new"},
        {"id": "f1", "label": "user", "type": "CONCEALED", "value": "admin"},
        {"label": "port", "value": "5432", "type": "CONCEALED"},
    ]


def test_edit_an_ambiguous_label_fails_without_writing(fake: FakeConnect) -> None:
    fields = fake.items["v1"]["i1"]["fields"]
    assert isinstance(fields, list)
    fields.append({"id": "f9", "label": "password", "type": "CONCEALED", "value": "x"})
    with pytest.raises(secrets.SecretsError, match="more than one field labeled"):
        store(fake).edit("ops", "db", {"password": "new"})
    assert ("PUT", "/v1/vaults/v1/items/i1") not in fake.requests


def test_delete_removes_the_item(fake: FakeConnect) -> None:
    store(fake).delete("ops", "db")
    assert fake.items["v1"] == {}


@pytest.mark.parametrize(
    "call",
    [
        functools.partial(secrets.Store.get, vault="ops", item="nope"),
        functools.partial(secrets.Store.edit, vault="ops", item="nope", fields={}),
        functools.partial(secrets.Store.delete, vault="ops", item="nope"),
        functools.partial(
            secrets.Store.move, vault="ops", item="nope", destination="spare"
        ),
    ],
)
def test_a_missing_item_names_its_vault(
    fake: FakeConnect, call: Callable[[secrets.Store], object]
) -> None:
    with pytest.raises(secrets.SecretsError) as caught:
        call(store(fake))
    assert str(caught.value) == "no item 'nope' in vault 'ops'"


# Moving.


def test_move_copies_then_deletes(fake: FakeConnect) -> None:
    fake.items["v1"]["i1"]["tags"] = ["db"]
    moved = store(fake).move("ops", "db", "spare")
    assert fake.items["v1"] == {}
    copy = fake.items["v2"][moved.id]
    assert copy["vault"] == {"id": "v2"}
    assert copy["tags"] == ["db"]
    assert "version" not in copy
    assert (moved.vault_id, moved.vault) == ("v2", "spare")
    assert [f.value for f in moved.fields] == [VALUE, "admin"]


@pytest.mark.parametrize(
    ("fail", "fail_after"),
    [
        ({"POST": 500}, {}),
        ({"POST": 400}, {}),
        ({}, {"POST": 500}),
        ({}, {"POST": 409}),
        ({"DELETE /v1/vaults/v1/items/i1": 403}, {}),
        ({"DELETE /v1/vaults/v1/items/i1": 503}, {}),
    ],
)
def test_a_failed_move_leaves_nothing_behind(
    fake: FakeConnect, fail: dict[str, int], fail_after: dict[str, int]
) -> None:
    before = json.dumps(fake.items["v1"])
    fake.fail, fake.fail_after = fail, fail_after
    with pytest.raises(secrets.SecretsError) as caught:
        store(fake).move("ops", "db", "spare")
    assert fake.items["v2"] == {}
    assert json.dumps(fake.items["v1"]) == before
    assert VALUE not in str(caught.value)


def test_a_delete_that_fails_after_deleting_keeps_the_copy(
    fake: FakeConnect,
) -> None:
    fake.fail_after = {"DELETE": 500}
    moved = store(fake).move("ops", "db", "spare")
    assert fake.items["v1"] == {}
    assert fake.items["v2"][moved.id]["title"] == "db"


def test_a_title_like_the_items_id_does_not_count_as_the_item(
    fake: FakeConnect,
) -> None:
    fake.item("v1", "i1")
    fake.fail_after = {"DELETE": 500}
    moved = store(fake).move("ops", "db", "spare")
    assert "i1" not in fake.items["v1"]
    assert fake.items["v2"][moved.id]["title"] == "db"


def test_a_failed_check_after_a_failed_delete_keeps_the_copy(
    fake: FakeConnect,
) -> None:
    fake.fail = {"DELETE": 503}
    real = fake.handle

    def handle(method: str, path: str, auth: str, body: Json | None) -> object:
        # The check after the failed delete is the first GET of vault v1's items
        # that follows a DELETE.
        if (method, path) == ("GET", "/v1/vaults/v1/items") and any(
            m == "DELETE" for m, _ in fake.requests
        ):
            fake.requests.append((method, path))
            return 503
        return real(method, path, auth, body)

    fake.handle = handle  # type: ignore[method-assign]
    with pytest.raises(secrets.SecretsError) as caught:
        store(fake).move("ops", "db", "spare")
    assert str(caught.value) == (
        "the move couldn't tell whether it deleted item 'db' from vault 'ops',"
        " so it kept the copy in vault 'spare'"
    )
    assert fake.items["v1"]["i1"]["title"] == "db"
    assert [i["title"] for i in fake.items["v2"].values()] == ["db"]


def test_a_failed_cleanup_says_a_copy_may_remain(fake: FakeConnect) -> None:
    fake.fail_after = {"POST": 500}
    fake.fail = {"DELETE": 403}
    with pytest.raises(secrets.SecretsError, match="may remain in vault 'spare'"):
        store(fake).move("ops", "db", "spare")
    assert fake.items["v1"]["i1"]["title"] == "db"


def test_a_failed_cleanup_after_a_failed_delete_says_a_copy_may_remain(
    fake: FakeConnect,
) -> None:
    fake.fail = {"DELETE": 403}
    with pytest.raises(secrets.SecretsError, match="may remain in vault 'spare'"):
        store(fake).move("ops", "db", "spare")
    assert fake.items["v1"]["i1"]["title"] == "db"
    assert [i["title"] for i in fake.items["v2"].values()] == ["db"]


def test_move_refuses_an_item_with_files(fake: FakeConnect) -> None:
    fake.items["v1"]["i1"]["files"] = [{"id": "file1"}]
    with pytest.raises(secrets.SecretsError, match="has files"):
        store(fake).move("ops", "db", "spare")
    assert fake.items["v2"] == {}


def test_move_refuses_a_title_the_destination_has(fake: FakeConnect) -> None:
    fake.item("v2", "db", password="other")  # noqa: S106
    with pytest.raises(secrets.SecretsError, match="vault 'spare' already has an item"):
        store(fake).move("ops", "db", "spare")
    assert "i1" in fake.items["v1"]


def test_store_defaults_to_connect_with_the_keychain_token(
    fake: FakeConnect,
    config: Callable[[list[str]], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config([fake.url])
    monkeypatch.setenv(secrets.TEST_TOKEN_ENV, fake.token)
    assert secrets.Store().get("ops", "db").title == "db"
    assert "Authorization" not in repr(secrets.connect())


@pytest.mark.parametrize("prefix", ["", "op://"])
def test_parse_ref_strips_openssh_query(prefix: str) -> None:
    assert secrets.parse_ref(f"{prefix}vault/item/private key?ssh-format=openssh") == (
        "vault",
        "item",
        "private key",
    )


@pytest.mark.parametrize(
    "query", ["ssh-format=pkcs8", "attribute=otp", "ssh-format=openssh&x=1", ""]
)
def test_reference_queries_are_exact(fake: FakeConnect, query: str) -> None:
    reference = f"ops/db/password?{query}"
    with pytest.raises(secrets.SecretsError) as caught:
        secrets.parse_ref(reference)
    assert str(caught.value) == f"{reference!r} has an unsupported reference query"
    with pytest.raises(secrets.SecretsError) as caught:
        store(fake).read(reference)
    assert str(caught.value) == f"{reference!r} has an unsupported reference query"


@pytest.fixture
def signing_pem(fake: FakeConnect) -> bytes:
    key = ed25519.Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    fake.item("v1", "signing", **{"private key": pem.decode()})
    return pem


@pytest.mark.parametrize("kind", ["ed25519", "rsa"])
@pytest.mark.parametrize("prefix", ["", "op://"])
def test_read_converts_signing_keys(fake: FakeConnect, kind: str, prefix: str) -> None:
    key = (
        ed25519.Ed25519PrivateKey.generate()
        if kind == "ed25519"
        else rsa.generate_private_key(public_exponent=65537, key_size=2048)
    )
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    fake.item("v1", "signing", **{"private key": pem})
    reader = store(fake)
    assert reader.read("ops/signing/private key") == pem
    converted = reader.read(f"{prefix}ops/i2/private key?ssh-format=openssh")
    assert converted.startswith("-----BEGIN " + "OPENSSH PRIVATE KEY-----\n")
    loaded = serialization.load_ssh_private_key(converted.encode(), password=None)
    assert loaded.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    ) == key.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    )


@pytest.mark.parametrize("kind", ["encrypted", "malformed", "unsupported"])
def test_read_refuses_invalid_signing_keys(
    fake: FakeConnect, signing_pem: bytes, kind: str
) -> None:
    if kind == "malformed":
        pem = signing_pem.replace(b"PRIVATE KEY", b"BROKEN KEY")
    else:
        key = (
            ed25519.Ed25519PrivateKey.generate()
            if kind == "encrypted"
            else x25519.X25519PrivateKey.generate()
        )
        encryption = (
            serialization.BestAvailableEncryption(b"example-passphrase")
            if kind == "encrypted"
            else serialization.NoEncryption()
        )
        pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption
        )
    fake.item("v1", "refused", **{"private key": pem.decode()})
    with pytest.raises(secrets.SecretsError) as caught:
        store(fake).read("ops/refused/private key?ssh-format=openssh")
    assert (
        str(caught.value) == "field 'private key' cannot convert to OpenSSH private key"
    )
    assert not any(line in str(caught.value) for line in pem.decode().splitlines())
    assert caught.value.__suppress_context__


def test_converted_key_reaches_only_ssh_add_stdin(
    fake: FakeConnect,
    signing_pem: bytes,
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    def fake_connect(**_kwargs: object) -> secrets.Connect:
        return secrets.Connect(fake.token, [fake.url])

    mocker.patch.object(secrets, "connect", autospec=True, side_effect=fake_connect)
    settings = build_settings()
    refs = dataclasses.replace(
        settings.credentials[0],
        gh="ops/db/password",
        docker=None,
        signing="ops/signing/private key?ssh-format=openssh",
    )
    settings = dataclasses.replace(settings, credentials=(refs,))
    delivery = credentials.deliver(run_request(), settings, tmp_path)
    assert delivery.signing is not None
    assert delivery.signing.startswith("-----BEGIN " + "OPENSSH PRIVATE KEY-----\n")
    assert delivery.signing not in repr(delivery)
    popen = mocker.patch.object(subprocess, "Popen", autospec=True)
    agent = popen.return_value
    mocker.patch.object(credentials, "agent_ready", autospec=True)
    add = mocker.patch.object(
        subprocess,
        "run",
        autospec=True,
        return_value=subprocess.CompletedProcess([], 0),
    )
    assert credentials.signing_agent(delivery.signing, tmp_path, 10) is agent
    assert add.call_args.args == ([host_tools.resolve("ssh-add"), "-"],)
    assert add.call_args.kwargs["input"] == delivery.signing.encode()
    for path in tmp_path.rglob("*"):
        if path.is_file():
            content = path.read_bytes()
            assert delivery.signing.encode() not in content
            assert signing_pem not in content


def test_read_hides_unsupported_algorithm_errors(
    fake: FakeConnect, signing_pem: bytes, mocker: MockerFixture
) -> None:
    def fail(_data: bytes, password: bytes | None) -> None:
        assert password is None
        raise UnsupportedAlgorithm(signing_pem.decode())

    mocker.patch.object(
        serialization, "load_pem_private_key", autospec=True, side_effect=fail
    )
    with pytest.raises(secrets.SecretsError) as caught:
        store(fake).read("ops/signing/private key?ssh-format=openssh")
    assert (
        str(caught.value) == "field 'private key' cannot convert to OpenSSH private key"
    )
    assert caught.value.__suppress_context__
