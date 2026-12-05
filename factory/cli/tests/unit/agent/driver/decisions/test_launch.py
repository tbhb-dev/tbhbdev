"""Test coordinator launch decisions with literal values."""

import dataclasses
import http.client
import json

import pytest
from agent_example import LINUX, settings
from driver_run_example import BUILD

from tbhbdev.agent.launch.decisions import launch
from tbhbdev.agent.model import Harness, Invalid, Profile
from tbhbdev.identity.models import AGY_MODELS

CONFIG = settings()
COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize(
    ("existing_name", "ref", "message"),
    [
        (
            "example",
            None,
            ("run metadata already exists. Run `tbhbdev agent clean --force example`"),
        ),
        (
            None,
            "main",
            (
                "--ref applies only to a review or read run. "
                "For a build run use --fetch-ref REF --start-ref REF"
            ),
        ),
    ],
)
def test_check_refuses(
    existing_name: str | None, ref: str | None, message: str
) -> None:
    with pytest.raises(Invalid) as caught:
        launch.check(BUILD, CONFIG, LINUX, existing_name=existing_name, ref=ref)
    assert str(caught.value) == message


@pytest.mark.parametrize("profile", [None, "Primary", "primary"])
def test_profile(profile: str | None) -> None:
    run = dataclasses.replace(
        BUILD, harness=Harness.CLAUDE, reason="example", claude_profile=profile
    )
    assert launch.check(
        run, CONFIG, LINUX, existing_name=None, ref=None
    ) == dataclasses.replace(run, claude_profile="primary")


def test_unknown_profile() -> None:
    run = dataclasses.replace(BUILD, harness=Harness.CLAUDE, claude_profile="Missing")
    with pytest.raises(Invalid, match="claude profile 'Missing' isn't defined"):
        launch.check(run, CONFIG, LINUX, existing_name=None, ref=None)


def test_review_ref_allowed() -> None:
    run = dataclasses.replace(BUILD, profile=Profile.REVIEW, commit=COMMIT)
    assert launch.check(run, CONFIG, LINUX, existing_name=None, ref="topic") == run
    assert launch.check(BUILD, CONFIG, LINUX, existing_name=None, ref=None) == BUILD


@pytest.mark.parametrize(
    ("local", "remote", "matches"),
    [("one", "one", True), ("one", "two", False), ("", "one", False)],
)
def test_version(local: str, remote: str, matches: bool) -> None:
    if matches:
        assert launch.same_version(local, remote) is None
    else:
        with pytest.raises(Invalid) as caught:
            launch.same_version(local, remote)
        assert (
            str(caught.value) == f"version mismatch: driver {local!r}; host {remote!r}"
        )


@pytest.mark.parametrize(
    ("ref", "text", "result"),
    [
        (COMMIT, "", COMMIT),
        ("a" * 64, "", "a" * 64),
        ("topic", f"{COMMIT}\trefs/heads/topic\n", COMMIT),
        ("tag", f"{'a' * 40}\trefs/tags/tag\n{COMMIT}\trefs/tags/tag^{{}}\n", COMMIT),
        ("topic", "", None),
        ("topic", "bad refs/heads/topic\n", None),
        ("topic", f"{COMMIT} refs/heads/topic\n{'b' * 40} refs/tags/topic\n", None),
    ],
)
def test_ref(ref: str, text: str, result: str | None) -> None:
    if result is None:
        with pytest.raises(Invalid) as caught:
            launch.resolve_ref(ref, text)
        assert str(caught.value) == f"ref {ref!r} doesn't resolve to one commit"
    else:
        assert launch.resolve_ref(ref, text) == result


@pytest.mark.parametrize(
    ("harness", "model", "allow", "valid"),
    [
        (Harness.CODEX, "example", False, True),
        (Harness.CLAUDE, "example", False, True),
        (Harness.AGY, "gemini-example", False, True),
        (Harness.AGY, "example", True, True),
        (Harness.AGY, "example", False, False),
        (Harness.AGY, "gemini", False, False),
    ],
)
def test_model(harness: Harness, model: str, allow: bool, valid: bool) -> None:
    if valid:
        assert launch.check_model(harness, model, allow_non_gemini=allow) is None
    else:
        with pytest.raises(Invalid) as caught:
            launch.check_model(harness, model, allow_non_gemini=allow)
        rule, heading, *models = str(caught.value).splitlines()
        assert rule == "agy requires a gemini-* model or --allow-non-gemini"
        assert heading == "Models reported by agy"
        assert [model.strip() for model in models] == list(AGY_MODELS)


def test_peeled_tag_does_not_hide_an_ambiguous_branch() -> None:
    text = (
        f"{'b' * 40} refs/heads/topic\n{'a' * 40} refs/tags/topic\n"
        f"{COMMIT} refs/tags/topic^{{}}\n"
    )
    with pytest.raises(Invalid) as caught:
        launch.resolve_ref("topic", text)
    assert str(caught.value) == "ref 'topic' doesn't resolve to one commit"


def test_ref_branch_and_tag_may_share_a_commit() -> None:
    refs = f"{COMMIT} refs/heads/topic\n{COMMIT} refs/tags/topic\n"
    assert launch.resolve_ref("topic", refs) == COMMIT


@pytest.mark.parametrize(
    ("profile", "ref", "resolved"),
    [
        (Profile.READ, None, "main"),
        (Profile.READ, "topic", "topic"),
        (Profile.REVIEW, None, "HEAD"),
        (Profile.BUILD, None, "HEAD"),
    ],
)
def test_ref_defaults_to_main_for_a_read_run(
    profile: Profile, ref: str | None, resolved: str
) -> None:
    assert launch.ref_for(profile, ref) == resolved


def test_a_read_run_needs_no_ref_and_pins_a_commit() -> None:
    run = dataclasses.replace(BUILD, profile=Profile.READ, commit="0" * 40)
    assert launch.check(run, CONFIG, LINUX, existing_name=None, ref=None) == run


class _FakeResponse:
    def __init__(self, status: int, body: object) -> None:
        self.status = status
        self._body = json.dumps(body).encode()

    def read(self) -> bytes:
        return self._body


class _FakeConn:
    def __init__(self, responses: list[_FakeResponse | Exception]) -> None:
        self.calls: list[tuple[str, str]] = []
        self._responses = responses

    def __call__(self, host: str, timeout: int) -> _FakeConn:
        del host, timeout
        return self

    def request(self, method: str, path: str) -> None:
        self.calls.append((method, path))
        if isinstance(self._responses[0], Exception):
            raise self._responses.pop(0)

    def getresponse(self) -> _FakeResponse:
        resp = self._responses.pop(0)
        assert isinstance(resp, _FakeResponse)
        return resp

    def close(self) -> None:
        pass


def test_read_agy_usage_requires_url_and_valid_scheme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TBHB_MIMIR_URL", raising=False)
    with pytest.raises(OSError, match="TBHB_MIMIR_URL is not set"):
        launch.read_agy_usage("acct")
    monkeypatch.setenv("TBHB_MIMIR_URL", "ftp://mimir")
    with pytest.raises(ValueError, match="invalid mimir URL"):
        launch.read_agy_usage("acct")


def test_read_agy_usage_queries_mimir_and_parses_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    util = {
        "status": "success",
        "data": {
            "result": [
                {
                    "metric": {
                        "agent_plan_window": "5h",
                        "agent_plan_bucket": "gemini",
                        "agent_capacity_freshness": "fresh",
                    },
                    "value": [100.0, "0.97"],
                }
            ]
        },
    }
    reset = {
        "status": "success",
        "data": {
            "result": [
                {
                    "metric": {
                        "agent_plan_window": "5h",
                        "agent_plan_bucket": "gemini",
                    },
                    "value": [100.0, "200.0"],
                }
            ]
        },
    }
    conn = _FakeConn([_FakeResponse(200, util), _FakeResponse(200, reset)])
    monkeypatch.setattr(http.client, "HTTPConnection", conn)
    monkeypatch.setenv("TBHB_MIMIR_URL", "http://mimir.example.net:9009")

    windows = launch.read_agy_usage("acct")
    assert windows == (launch.AgyWindow("5h", "gemini", 0.97, 200.0, 100.0, "fresh"),)
    assert all(path.startswith("/api/v1/query?query=") for _, path in conn.calls)


@pytest.mark.parametrize(
    ("response", "exc_type", "match"),
    [
        (OSError("down"), OSError, "mimir query failed"),
        (_FakeResponse(500, {}), OSError, "mimir returned HTTP 500"),
        (_FakeResponse(200, {"status": "error"}), ValueError, "did not succeed"),
        (
            _FakeResponse(200, {"status": "success", "data": []}),
            OSError,
            "missing result list",
        ),
    ],
)
def test_read_agy_usage_rejects_mimir_errors(
    monkeypatch: pytest.MonkeyPatch,
    response: _FakeResponse | Exception,
    exc_type: type[Exception],
    match: str,
) -> None:
    conn = _FakeConn([response])
    monkeypatch.setattr(http.client, "HTTPSConnection", conn)
    monkeypatch.setenv("TBHB_MIMIR_URL", "https://mimir.example.net/prometheus/")
    with pytest.raises(exc_type, match=match):
        launch.read_agy_usage("acct")
    assert conn.calls[0][1].startswith("/prometheus/api/v1/query?query=")
