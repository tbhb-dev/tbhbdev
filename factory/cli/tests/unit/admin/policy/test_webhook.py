"""Creating an organization webhook passes one form of body and hides its secret."""

# cspell:words nottbhb

import json
from typing import TYPE_CHECKING

import httpx2
import pytest

from tbhbdev.admin import command as admin
from tbhbdev.admin.policy import rules, webhook
from tbhbdev.testing.fixtures import admin_request

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbdev.testing.fixtures.admin_request import Fake

fake = admin_request.fake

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
    "events": ["pull_request", "push"],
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
    fake: Fake,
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

    assert admin.main(argv, "admin", runtime=fake.runtime) == status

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
