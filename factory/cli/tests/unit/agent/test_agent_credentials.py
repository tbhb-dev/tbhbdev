"""Fake Connect reads, private destinations and GitHub App token minting."""

import dataclasses
import json
from functools import partial
from typing import TYPE_CHECKING
from unittest.mock import Mock

import httpx2
import pytest
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from tbhbdev import secrets
from tbhbdev.agent import credentials
from tbhbdev.agent.model import Harness, Invalid, Profile
from tbhbdev.gh_app import api, runtime, signing
from tbhbdev.testing.builders.agent_host_example import (
    build_settings,
    constant,
    git,
    host_settings,
    pull_requests_app_settings,
    repository,
    run_request,
)
from tbhbdev.testing.builders.credential_values import VALUES, reader

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pytest_mock import MockerFixture

    from tbhbdev.agent.model import Credentials, Settings
    from tbhbdev.testing.fakes.connect import FakeConnect


BUILD_REFUSAL = "pull-requests App token unavailable; build refused"
BUILD_TOKEN = "example-build-token"  # noqa: S105 -- stub credential
BUILD_PERMISSIONS = {
    "contents": "write",
    "pull_requests": "write",
    "workflows": "write",
}
REVIEW_TOKEN = "example-review-token"  # noqa: S105 -- stub credential
REVIEW_PERMISSIONS = dict.fromkeys(
    ("contents", "pull_requests", "checks", "statuses", "actions"), "read"
)


@pytest.fixture(autouse=True)
def fake_reader(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(secrets, "read", reader(VALUES, calls))
    return calls


REPOSITORY_PROFILES = [p for p in Profile if p is not Profile.SCRATCH]


def test_a_scratch_run_gets_no_github_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_reader: list[str]
) -> None:
    monkeypatch.setattr(credentials, "installation_token", Mock(side_effect=OSError))
    value = run_request(profile="scratch", repo="")
    result = credentials.deliver(value, host_settings(), tmp_path)
    assert result.signing is None
    assert not (tmp_path / "gh" / "hosts.yml").exists()
    assert fake_reader == ["example/docker/value"]


@pytest.mark.parametrize("harness", Harness)
@pytest.mark.parametrize("profile", REPOSITORY_PROFILES)
def test_each_credential_only_reaches_its_destination(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_reader: list[str],
    harness: Harness,
    profile: Profile,
) -> None:
    def installation(actual: object, repository: str) -> str:
        assert actual == host_settings().credentials[0]
        assert repository == value.repo
        return "example-installation"

    monkeypatch.setattr(credentials, "installation_token", installation)
    value = run_request(
        harness=harness.value,
        profile=profile.value,
        commit="0" * 40 if profile is not Profile.BUILD else None,
        claude_profile="primary" if harness is Harness.CLAUDE else None,
        reason="example reason" if harness is Harness.CLAUDE else None,
        timeout=900,
    )
    settings = host_settings() if profile is not Profile.BUILD else build_settings()
    result = credentials.deliver(value, settings, tmp_path)
    assert result.signing == (
        VALUES["example/signing/key"] if profile is Profile.BUILD else None
    )
    assert result.claude_profile == ("primary" if harness is Harness.CLAUDE else None)
    assert result.env == {"TBHBDEV_AGENT_RUN": "1"} | (
        {credentials.CLAUDE_TOKEN_ENV: VALUES["example/primary/token"]}
        if harness is Harness.CLAUDE
        else {}
    )
    gh = yaml.safe_load((tmp_path / "gh" / "hosts.yml").read_text())
    assert gh == {
        "github.com": {
            "oauth_token": "example-installation"
            if profile is not Profile.BUILD
            else VALUES["example/gh/value"],
            "git_protocol": "https",
        }
    }
    assert (tmp_path / "docker" / "config.json").read_text() == VALUES[
        "example/docker/value"
    ]
    assert {"gh", "docker"} <= {p.name for p in tmp_path.iterdir()}
    for directory, filename in (("gh", "hosts.yml"), ("docker", "config.json")):
        assert {p.name for p in (tmp_path / directory).iterdir()} == {filename}
        assert (tmp_path / directory).stat().st_mode & 0o777 == 0o700
        assert (tmp_path / directory / filename).stat().st_mode & 0o777 == 0o600
    for marker in VALUES.values():
        assert marker not in repr(result)
    expected = ["example/gh/value"] if profile is Profile.BUILD else []
    expected += ["example/docker/value"]
    if harness is Harness.CLAUDE:
        expected.append("example/primary/token")
    if profile is Profile.BUILD:
        expected.append("example/signing/key")
    assert fake_reader == expected


@pytest.mark.parametrize(
    "failure",
    [
        Invalid,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        runtime.GitHubAppError,
    ],
)
def test_review_token_failure_never_delivers_the_broad_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_reader: list[str],
    failure: type[Exception],
) -> None:
    def fail(*_: object, **_keywords: object) -> api.Minted:
        message = "unprinted-app-material"
        raise failure(message)

    monkeypatch.setitem(VALUES, "example/app/pem", "example-pem")
    monkeypatch.setattr(api, "mint_token", fail)
    with pytest.raises(Invalid) as caught:
        credentials.deliver(
            run_request(profile="review", commit="0" * 40), host_settings(), tmp_path
        )
    assert str(caught.value) == (
        "reviews App token unavailable; review refused "
        f"(step: mint; error: {failure.__name__})"
    )
    assert fake_reader == ["example/app/client", "example/app/pem"]
    assert {p.name for p in tmp_path.iterdir()} == {"xdg"}


def test_anonymous_docker_reads_no_docker_credential(
    tmp_path: Path, fake_reader: list[str]
) -> None:
    original = build_settings()
    config = dataclasses.replace(
        original,
        credentials=(dataclasses.replace(original.credentials[0], docker=None),),
    )
    credentials.deliver(run_request(), config, tmp_path)
    assert fake_reader == ["example/gh/value", "example/signing/key"]
    assert json.loads((tmp_path / "docker" / "config.json").read_text()) == {
        "auths": {}
    }


@pytest.mark.parametrize("value", ["", " ", "\n\t", None])
def test_claude_empty_or_failed_read_names_profile_and_reference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    value: str | None,
) -> None:
    def read(reference: str, **_kwargs: object) -> str:
        if reference != "example/primary/token":
            return VALUES[reference]
        if value is None:
            message = "example read error"
            raise secrets.SecretsError(message)
        return value

    monkeypatch.setattr(secrets, "read", read)
    no_wait = partial(credentials.read, pause=constant(None))
    mocker.patch.object(credentials, "read", autospec=True, side_effect=no_wait)
    with pytest.raises(Invalid) as caught:
        credentials.deliver(
            run_request(harness="claude", claude_profile="primary", reason="example"),
            build_settings(),
            tmp_path,
        )
    assert (
        str(caught.value)
        == "Claude capacity source primary cannot read credential reference "
        "example/primary/token" + (": example read error" if value is None else "")
    )


def test_unknown_claude_profile(tmp_path: Path) -> None:
    with pytest.raises(
        Invalid, match=r"^Claude capacity source 'unknown' is not configured$"
    ):
        credentials.deliver(
            run_request(harness="claude", claude_profile="unknown", reason="example"),
            build_settings(),
            tmp_path,
        )


@pytest.mark.parametrize("failure", [None, "host", "mint"])
def test_installation_token_is_read_only(
    monkeypatch: pytest.MonkeyPatch,
    failure: str | None,
    fake_reader: list[str],
) -> None:
    monkeypatch.setitem(VALUES, "example/app/pem", "example-pem")
    seen: list[dict[str, object]] = []

    def mint(_env: runtime.Env, **keywords: object) -> api.Minted:
        seen.append(keywords)
        if failure == "mint":
            message = "request failed"
            raise runtime.GitHubAppError(message)
        return api.Minted("example-installation", 2000)

    monkeypatch.setattr(api, "mint_token", mint)
    repository = (
        "example.com/tbhb-dev/example-repo"
        if failure == "host"
        else "tbhb-dev/example-repo"
    )
    references = host_settings().credentials[0]
    if failure:
        with pytest.raises(Invalid) as caught:
            credentials.installation_token(references, repository)
        if failure == "host":
            assert str(caught.value) == "reviews app supports github.com repositories"
    else:
        assert (
            credentials.installation_token(references, repository)
            == "example-installation"
        )
    assert seen == (
        []
        if failure == "host"
        else [
            {
                "app_id": "example-client",
                "pem": VALUES["example/app/pem"],
                "repository": "tbhb-dev/example-repo",
                "permissions": credentials.REVIEW_PERMISSIONS,
            }
        ]
    )
    assert fake_reader == (
        [] if failure == "host" else ["example/app/client", "example/app/pem"]
    )


def test_review_token_request_is_read_only_for_only_run_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    monkeypatch.setitem(VALUES, "example/app/pem", pem)
    requests: list[httpx2.Request] = []
    replies = {
        ("GET", "/repos/tbhb-dev/example-repo/installation"): httpx2.Response(
            200, json={"id": 7}
        ),
        ("POST", "/app/installations/7/access_tokens"): httpx2.Response(
            201,
            json={
                "token": "example-installation",
                "expires_at": "2030-01-01T00:00:00Z",
            },
        ),
    }

    def respond(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return replies[request.method, request.url.path]

    env = runtime.Env(
        tmp_path,
        lambda: 1000,
        secrets.Store,
        runtime.run_openssl,
        httpx2.MockTransport(respond),
    )

    def fake_default_env(**_kwargs: object) -> runtime.Env:
        return env

    monkeypatch.setattr(runtime, "default_env", fake_default_env)
    credentials.deliver(
        run_request(profile="review", commit="0" * 40), host_settings(), tmp_path
    )
    assert [(request.method, request.url.path) for request in requests] == list(replies)
    assert json.loads(requests[1].content) == {
        "permissions": REVIEW_PERMISSIONS,
        "repositories": ["example-repo"],
    }


@pytest.mark.parametrize(
    ("reference", "label", "profile"),
    [
        ("example/gh/value", "gh", "build"),
        ("example/docker/value", "docker", "build"),
        ("example/signing/key", "signing", "build"),
        ("example/app/client", "reviews app", "app"),
        ("example/app/pem", "reviews app", "app"),
    ],
)
def test_missing_credentials_report_only_label_and_reference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reference: str,
    label: str,
    profile: str,
) -> None:
    def read(actual: str, **_kwargs: object) -> str:
        return "" if actual == reference else VALUES[actual]

    def installation(*_args: object) -> str:
        message = "unprinted-marker"
        raise runtime.GitHubAppError(message)

    monkeypatch.setattr(secrets, "read", read)
    if profile != "app":
        monkeypatch.setattr(credentials, "installation_token", installation)

    def perform() -> object:
        if profile == "app":
            return credentials.installation_token(
                host_settings().credentials[0], "tbhb-dev/example-repo"
            )
        return credentials.deliver(
            run_request(
                profile=profile, commit="0" * 40 if profile == "review" else None
            ),
            host_settings() if profile == "review" else build_settings(),
            tmp_path,
        )

    with pytest.raises(Invalid) as caught:
        perform()
    assert str(caught.value) == f"{label} cannot read credential reference {reference}"


def test_app_token_scope_ignores_planted_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_reader: list[str]
) -> None:
    _, clone = repository(tmp_path / "repo")
    git(
        clone,
        "config",
        "remote.origin.url",
        "https://github.com/example-other/other.git",
    )
    env = runtime.Env(tmp_path, lambda: 1000, secrets.Store, runtime.run_openssl)

    def fake_default_env(**_kwargs: object) -> runtime.Env:
        return env

    monkeypatch.setattr(runtime, "default_env", fake_default_env)
    monkeypatch.setitem(VALUES, "example/app/pem", "fake pem")
    scopes: list[object] = []

    def mint(_env: runtime.Env, **keywords: object) -> api.Minted:
        scopes.append(keywords["repository"])
        return api.Minted("fake installation", 2000)

    monkeypatch.setattr(api, "mint_token", mint)
    value = run_request(profile="review", commit="0" * 40)
    credentials.deliver(value, host_settings(), tmp_path)
    assert scopes == ["tbhb-dev/example-repo"]
    assert fake_reader[:2] == ["example/app/client", "example/app/pem"]


@pytest.mark.parametrize("missing", ["client", "pem"])
def test_reviews_app_without_configured_references_is_refused(missing: str) -> None:
    references = host_settings().credentials[0]
    references = dataclasses.replace(
        references,
        reviews_app_client_id=None
        if missing == "client"
        else references.reviews_app_client_id,
        reviews_app_pem=None if missing == "pem" else references.reviews_app_pem,
    )
    with pytest.raises(Invalid) as caught:
        credentials.installation_token(references, "tbhb-dev/example-repo")
    assert str(caught.value) == "reviews App credentials are not configured"


@pytest.mark.parametrize("profile", REPOSITORY_PROFILES)
def test_without_build_github_credential(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_reader: list[str],
    profile: Profile,
) -> None:
    original = host_settings()
    config = dataclasses.replace(
        original,
        credentials=(dataclasses.replace(original.credentials[0], gh=None),),
    )

    def installation(actual: object, repository: str) -> str:
        assert actual == config.credentials[0]
        assert repository == "tbhb-dev/example-repo"
        return "example-installation"

    monkeypatch.setattr(credentials, "installation_token", installation)
    credentials.deliver(
        run_request(
            profile=profile.value,
            commit="0" * 40 if profile is not Profile.BUILD else None,
        ),
        config,
        tmp_path,
    )
    assert fake_reader == (
        ["example/docker/value", "example/signing/key"]
        if profile is Profile.BUILD
        else ["example/docker/value"]
    )
    gh = tmp_path / "gh"
    if profile is Profile.BUILD:
        assert gh.stat().st_mode & 0o777 == 0o700
        assert list(gh.iterdir()) == []
        assert not (gh / "hosts.yml").exists()
    else:
        assert yaml.safe_load((gh / "hosts.yml").read_text()) == {
            "github.com": {
                "oauth_token": "example-installation",
                "git_protocol": "https",
            }
        }


def pull_requests_settings(*, gh: str | None = None) -> Settings:
    original = host_settings()
    return dataclasses.replace(
        original,
        credentials=(
            dataclasses.replace(
                original.credentials[0],
                gh=gh,
                pull_requests_app_client_id="example/app/client",
                pull_requests_app_pem="example/app/pem",
            ),
        ),
    )


def test_build_without_gh_mints_from_the_pull_requests_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, object]] = []

    def mint(_env: runtime.Env, **keywords: object) -> api.Minted:
        seen.append(keywords)
        return api.Minted(BUILD_TOKEN, 2000)

    monkeypatch.setattr(api, "mint_token", mint)
    monkeypatch.setitem(VALUES, "example/app/pem", "example-pem")
    credentials.deliver(run_request(), pull_requests_settings(), tmp_path)
    assert seen == [
        {
            "app_id": VALUES["example/app/client"],
            "pem": VALUES["example/app/pem"],
            "repository": "tbhb-dev/example-repo",
            "permissions": BUILD_PERMISSIONS,
        }
    ]
    assert yaml.safe_load((tmp_path / "gh" / "hosts.yml").read_text()) == {
        "github.com": {
            "oauth_token": BUILD_TOKEN,
            "git_protocol": "https",
        }
    }


def test_build_token_request_names_one_repository_and_write_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    monkeypatch.setitem(VALUES, "example/app/pem", pem)
    requests: list[httpx2.Request] = []
    replies = {
        ("GET", "/repos/tbhb-dev/example-repo/installation"): httpx2.Response(
            200, json={"id": 7}
        ),
        ("POST", "/app/installations/7/access_tokens"): httpx2.Response(
            201,
            json={
                "token": BUILD_TOKEN,
                "expires_at": "2030-01-01T00:00:00Z",
            },
        ),
    }

    def respond(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return replies[request.method, request.url.path]

    def no_key_file(*_args: object) -> str:
        raise AssertionError

    env = runtime.Env(
        tmp_path / "state",
        lambda: 1000,
        secrets.Store,
        runtime.run_openssl,
        httpx2.MockTransport(respond),
    )

    def fake_default_env(**_kwargs: object) -> runtime.Env:
        return env

    monkeypatch.setattr(runtime, "default_env", fake_default_env)
    # The build path signs in memory, never through the key-file signer.
    monkeypatch.setattr(signing, "sign", no_key_file)
    credentials.deliver(run_request(), pull_requests_settings(), tmp_path)
    assert [(request.method, request.url.path) for request in requests] == list(replies)
    assert json.loads(requests[1].content) == {
        "permissions": BUILD_PERMISSIONS,
        "repositories": ["example-repo"],
    }
    assert (
        yaml.safe_load((tmp_path / "gh" / "hosts.yml").read_text())["github.com"][
            "oauth_token"
        ]
        == BUILD_TOKEN
    )


def test_build_with_gh_and_the_pull_requests_app_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: object, **_keywords: object) -> api.Minted:
        raise AssertionError

    monkeypatch.setattr(api, "mint_token", refuse)
    with pytest.raises(Invalid, match="conflicts with App references"):
        credentials.deliver(
            run_request(), pull_requests_settings(gh="example/gh/value"), tmp_path
        )
    assert not (tmp_path / "gh" / "hosts.yml").exists()


def test_build_refuses_when_the_pull_requests_app_token_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, object]] = []

    def fail(*_args: object, **keywords: object) -> api.Minted:
        seen.append(keywords)
        message = "never-log"
        raise runtime.GitHubAppError(message)

    monkeypatch.setattr(api, "mint_token", fail)
    monkeypatch.setitem(VALUES, "example/app/pem", "example-pem")
    with pytest.raises(Invalid) as caught:
        credentials.deliver(run_request(), pull_requests_settings(), tmp_path)
    assert len(seen) == 1
    assert str(caught.value) == f"{BUILD_REFUSAL} (step: mint; error: GitHubAppError)"
    assert caught.value.__cause__ is None
    assert not (tmp_path / "gh" / "hosts.yml").exists()


def test_review_ignores_the_pull_requests_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(VALUES, "example/app/pem", "example-pem")
    seen: list[dict[str, object]] = []

    def mint(_env: runtime.Env, **keywords: object) -> api.Minted:
        seen.append(keywords)
        return api.Minted(REVIEW_TOKEN, 2000)

    monkeypatch.setattr(api, "mint_token", mint)
    credentials.deliver(
        run_request(profile="review", commit="0" * 40),
        pull_requests_settings(),
        tmp_path,
    )
    assert [keywords["permissions"] for keywords in seen] == [
        credentials.REVIEW_PERMISSIONS
    ]
    assert (
        yaml.safe_load((tmp_path / "gh" / "hosts.yml").read_text())["github.com"][
            "oauth_token"
        ]
        == REVIEW_TOKEN
    )


@pytest.mark.parametrize("missing", ["client", "pem"])
def test_pull_requests_app_without_references_is_refused(missing: str) -> None:
    references = pull_requests_settings().credentials[0]
    references = dataclasses.replace(
        references,
        pull_requests_app_client_id=None
        if missing == "client"
        else references.pull_requests_app_client_id,
        pull_requests_app_pem=None
        if missing == "pem"
        else references.pull_requests_app_pem,
    )
    with pytest.raises(Invalid) as caught:
        credentials.pull_requests_token(references, "tbhb-dev/example-repo")
    assert str(caught.value) == "pull-requests App credentials are not configured"


@pytest.mark.parametrize("missing", ["client", "pem"])
def test_build_refuses_when_one_pull_requests_app_reference_is_missing(
    tmp_path: Path, missing: str
) -> None:
    settings = pull_requests_settings()
    creds = settings.credentials[0]
    references = dataclasses.replace(
        creds,
        pull_requests_app_client_id=None
        if missing == "client"
        else creds.pull_requests_app_client_id,
        pull_requests_app_pem=None if missing == "pem" else creds.pull_requests_app_pem,
    )
    settings = dataclasses.replace(settings, credentials=(references,))
    with pytest.raises(Invalid) as caught:
        credentials.deliver(run_request(), settings, tmp_path)
    assert str(caught.value) == f"{BUILD_REFUSAL} (step: configuration; error: Invalid)"


@pytest.mark.parametrize("reference", ["example/app/client", "example/app/pem"])
def test_pull_requests_token_names_the_unreadable_reference(
    monkeypatch: pytest.MonkeyPatch, reference: str
) -> None:
    def read(actual: str, **_kwargs: object) -> str:
        return "" if actual == reference else VALUES[actual]

    monkeypatch.setattr(secrets, "read", read)
    monkeypatch.setitem(VALUES, "example/app/pem", "example-pem")
    monkeypatch.setitem(VALUES, "example/app/client", "example-client")
    with pytest.raises(Invalid) as caught:
        credentials.pull_requests_token(
            pull_requests_settings().credentials[0], "tbhb-dev/example-repo"
        )
    assert (
        str(caught.value)
        == f"pull-requests app cannot read credential reference {reference}"
    )


def test_pull_requests_token_refuses_a_host_other_than_github(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(*_args: object, **_keywords: object) -> api.Minted:
        raise AssertionError

    monkeypatch.setattr(api, "mint_token", refuse)
    references = pull_requests_settings().credentials[0]
    with pytest.raises(Invalid) as caught:
        credentials.pull_requests_token(references, "example.com/o/r")
    assert str(caught.value) == "pull-requests app supports github.com repositories"


def test_fetch_token_without_reviews_refs_reads_the_account_credentials() -> None:
    settings = build_settings()
    assert (
        credentials.fetch_token(run_request(), settings) == VALUES["example/gh/value"]
    )


def test_build_fetch_fallback_requests_read_only_pull_requests_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = pull_requests_settings()
    references = dataclasses.replace(
        original.credentials[0], reviews_app_client_id=None, reviews_app_pem=None
    )
    settings = dataclasses.replace(original, credentials=(references,))
    request = run_request()

    def mint(actual: Credentials, repository: str, permissions: dict[str, str]) -> str:
        assert actual is references
        assert repository == request.repo
        assert permissions == {"contents": "read"}
        return BUILD_TOKEN

    monkeypatch.setattr(credentials, "pull_requests_token", mint)
    assert credentials.fetch_token(request, settings) == BUILD_TOKEN


@pytest.mark.parametrize("profile", REPOSITORY_PROFILES)
def test_harness_mints_permissions_for_the_profile(
    monkeypatch: pytest.MonkeyPatch, profile: Profile
) -> None:
    monkeypatch.setitem(VALUES, "example/app/pem", "example-pem")
    seen: list[dict[str, object]] = []

    def mint(_env: runtime.Env, **keywords: object) -> api.Minted:
        seen.append(keywords)
        return api.Minted(REVIEW_TOKEN, 2000)

    monkeypatch.setattr(api, "mint_token", mint)
    settings = pull_requests_settings()
    request = run_request(
        profile=profile.value, commit="0" * 40 if profile is not Profile.BUILD else None
    )
    assert credentials.github_token(request, settings.credentials[0]) == REVIEW_TOKEN
    scopes = [keywords["permissions"] for keywords in seen]
    if profile is Profile.BUILD:
        assert scopes == [BUILD_PERMISSIONS]
    else:
        assert scopes == [REVIEW_PERMISSIONS]
    assert all(keywords["repository"] == request.repo for keywords in seen)


PLANTED = "planted-value-never-shown"
NO_ANSWER = "no Connect endpoint answered GET /v1/vaults"
REFUSALS = {
    "build": BUILD_REFUSAL,
    "review": "reviews App token unavailable; review refused",
}
BOTH_PROFILES = pytest.mark.parametrize("profile", REFUSALS)
# The real reader, which `fake_reader` replaces in each test.
READ = secrets.read


@pytest.fixture
def fake(connect: Callable[[], FakeConnect], mocker: MockerFixture) -> FakeConnect:
    """A Connect API that holds each credential a build or a review reads."""
    server = connect()
    server.token = PLANTED
    server.tokens = {PLANTED: None}
    vault = server.vault("example")
    for item in ("app", "pr"):
        server.item(vault, item, client=PLANTED, pem=PLANTED)
    server.item(vault, "docker", value=PLANTED)
    server.item(vault, "signing", key=PLANTED)

    def connected(**_kwargs: object) -> secrets.Connect:
        return secrets.Connect(server.token, [server.url])

    mocker.patch.object(secrets, "read", autospec=False, new=READ)
    mocker.patch.object(secrets, "connect", autospec=True, side_effect=connected)
    minted = api.Minted("minted-token", 3600)
    mocker.patch.object(api, "mint_token", autospec=True, side_effect=constant(minted))
    return server


@pytest.fixture
def pauses(mocker: MockerFixture) -> list[float]:
    """Record each pause before a second read, and don't wait."""
    return record_pauses(mocker, lambda: None)


def record_pauses(mocker: MockerFixture, during: Callable[[], None]) -> list[float]:
    """Pass a pause to `read` that records its length and calls DURING."""
    waited: list[float] = []

    def pause(seconds: float) -> None:
        waited.append(seconds)
        during()

    read = partial(credentials.read, pause=pause)
    mocker.patch.object(credentials, "read", autospec=True, side_effect=read)
    return waited


def deliver(profile: str, tmp_path: Path) -> credentials.Delivery:
    commit = "a" * 40 if profile == "review" else None
    request = run_request(profile=profile, commit=commit)
    return credentials.deliver(request, pull_requests_app_settings(), tmp_path)


def refusal(profile: str, tmp_path: Path) -> str:
    with pytest.raises(Invalid) as caught:
        deliver(profile, tmp_path)
    return str(caught.value)


@BOTH_PROFILES
def test_a_read_that_fails_once_lets_the_run_start(
    tmp_path: Path, mocker: MockerFixture, fake: FakeConnect, profile: str
) -> None:
    def recover() -> None:
        fake.status = None

    fake.status = 503
    waited = record_pauses(mocker, recover)
    deliver(profile, tmp_path)
    assert "minted-token" in (tmp_path / "gh/hosts.yml").read_text()
    assert waited == [credentials.READ_PAUSE]


@BOTH_PROFILES
def test_a_second_failed_read_refuses_with_the_step_and_the_text(
    tmp_path: Path, fake: FakeConnect, pauses: list[float], profile: str
) -> None:
    fake.status = 503
    assert refusal(profile, tmp_path) == (
        f"{REFUSALS[profile]} (step: client id read; error: {NO_ANSWER})"
    )
    assert fake.requests == [("GET", "/v1/vaults")] * 2
    assert pauses == [credentials.READ_PAUSE]


@BOTH_PROFILES
@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_denied_read_refuses_at_once(
    tmp_path: Path, fake: FakeConnect, pauses: list[float], profile: str, status: int
) -> None:
    fake.status = status
    assert refusal(profile, tmp_path) == (
        f"{REFUSALS[profile]} (step: client id read; "
        f"error: Connect refused GET /v1/vaults: HTTP {status})"
    )
    assert (len(fake.requests), pauses) == (1, [])


@pytest.mark.parametrize(
    ("reference", "error"),
    [
        ("absent/app/client", "no vault 'absent'"),
        ("example/absent/client", "no item 'absent' in vault 'example'"),
        ("example/app/absent", "no field 'absent' in item 'app'"),
        ("example/app", "'example/app' is not a vault/item/field"),
        ("example/app/pem?x", "'example/app/pem?x' has an unsupported reference query"),
    ],
)
@BOTH_PROFILES
@pytest.mark.usefixtures("fake")
def test_a_wrong_reference_refuses_at_once(
    pauses: list[float], profile: str, reference: str, error: str
) -> None:
    refs = dataclasses.replace(
        pull_requests_app_settings().credentials[0],
        pull_requests_app_client_id=reference,
        reviews_app_client_id=reference,
    )
    commit = "a" * 40 if profile == "review" else None
    with pytest.raises(Invalid) as caught:
        credentials.github_token(run_request(profile=profile, commit=commit), refs)
    assert f"(step: client id read; error: {error}" in str(caught.value)
    assert pauses == []


@BOTH_PROFILES
@pytest.mark.parametrize("place", ["body", "fields"])
def test_a_refusal_never_shows_a_value_from_an_answer_of_connect(
    tmp_path: Path, fake: FakeConnect, pauses: list[float], profile: str, place: str
) -> None:
    if place == "body":
        fake.raw = PLANTED.encode()
    for item in fake.items["v1"].values():
        item["fields"] = [PLANTED]
    message = refusal(profile, tmp_path)
    assert PLANTED not in message
    assert "error: Connect sent an unexpected response" in message
    assert pauses == [credentials.READ_PAUSE]


@BOTH_PROFILES
@pytest.mark.parametrize("kind", [OSError, ValueError])
def test_a_refusal_names_only_the_class_of_another_error(
    mocker: MockerFixture, tmp_path: Path, profile: str, kind: type[Exception]
) -> None:
    record_pauses(mocker, lambda: None)
    mocker.patch.object(secrets, "read", autospec=True, side_effect=kind(PLANTED))
    assert refusal(profile, tmp_path) == (
        f"{REFUSALS[profile]} (step: client id read; error: {kind.__name__})"
    )
