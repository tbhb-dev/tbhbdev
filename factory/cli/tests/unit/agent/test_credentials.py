"""Unit tests for fresh GitHub token acquisition and delivery."""

import dataclasses
import subprocess
from functools import partial
from typing import TYPE_CHECKING, override
from unittest.mock import Mock

import pytest

from tbhbdev import secrets
from tbhbdev.agent import credentials
from tbhbdev.agent.model import Invalid
from tbhbdev.content import issue_client, issues
from tbhbdev.gh_app import api as gh_app_api
from tbhbdev.gh_app import runtime as gh_app_runtime
from tbhbdev.support import host_tools
from tbhbdev.testing.builders import agent_host_example as ex
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from pytest_mock import MockerFixture


@pytest.fixture(autouse=True)
def _no_wait(mocker: MockerFixture) -> None:
    """Pass a pause to `read` that doesn't wait."""
    read = partial(credentials.read, pause=ex.constant(None))
    mocker.patch.object(credentials, "read", autospec=True, side_effect=read)


def test_fresh_token_and_deliver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    req, app_cfg = ex.run_request(), ex.pull_requests_app_settings()
    refs, ft, dlv = app_cfg.credentials[0], credentials.fresh_token, credentials.deliver
    minted: list[tuple[str, dict[str, str]]] = []
    fail = [False]

    def mint(_refs: object, repo: str, perms: dict[str, str]) -> str:
        if fail[0]:
            raise Invalid(credentials.FRESH_REFUSAL)
        minted.append((repo, perms))
        return "fresh"

    monkeypatch.setattr(credentials, "pull_requests_token", mint)
    tok = credentials.StoredToken("old", 1000.0)
    assert ft(req, refs, tok, clock=lambda: 8200.0) == "fresh"
    assert minted == [(req.repo, credentials.PUSH_PERMISSIONS)]
    assert (ft(req, refs, tok, clock=lambda: 1060.0), len(minted)) == ("old", 1)
    monkeypatch.setattr(secrets, "read", ex.constant("static-gh"))
    assert ft(req, ex.build_settings().credentials[0]) == "static-gh"
    monkeypatch.setattr(credentials.time, "time", ex.constant(1000.0))
    monkeypatch.setattr(credentials, "installation_token", ex.constant("review"))
    got = dlv(req, app_cfg, tmp_path / "app")
    assert got.gh_token == credentials.StoredToken("fresh", 1000.0)
    assert "fresh" not in repr(got)
    want = "github.com:\n  git_protocol: https\n  oauth_token: fresh\n"
    assert (tmp_path / "app/gh/hosts.yml").read_text() == want
    assert dlv(req, ex.build_settings(), tmp_path / "s").gh_token is None
    rev = ex.run_request(profile="review", commit="0" * 40)
    assert dlv(rev, app_cfg, tmp_path / "r").gh_token is None
    fail[0] = True
    with pytest.raises(Invalid, match=credentials.FRESH_REFUSAL):
        ft(req, refs)


BUILD_REFUSAL = "pull-requests App token unavailable; build refused"
PR_VALUES = {
    "example/pr/client": "example-pr-client-secret",
    "example/pr/pem": "example-pr-pem-secret",
}


@pytest.mark.parametrize(
    ("scenario", "step", "error"),
    [
        ("missing_client", "configuration", "Invalid"),
        ("missing_pem", "configuration", "Invalid"),
        ("non_github_host", "configuration", "Invalid"),
        ("client_read", "client id read", "distinctive-client-read-failure"),
        ("key_read", "key read", "distinctive-key-read-failure"),
        ("mint_gh_app_error", "mint", "GitHubAppError"),
        ("mint_os_error", "mint", "OSError"),
    ],
)
def test_build_refusal_names_failed_step_and_error(
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    step: str,
    error: str,
) -> None:
    refs = ex.pull_requests_app_settings().credentials[0]
    req = ex.run_request(
        repo="example.com/tbhb-dev/example-repo"
        if scenario == "non_github_host"
        else "tbhb-dev/example-repo"
    )
    if scenario == "missing_client":
        refs = dataclasses.replace(refs, pull_requests_app_client_id=None)
    elif scenario == "missing_pem":
        refs = dataclasses.replace(refs, pull_requests_app_pem=None)

    def fake_read(reference: str, **_kwargs: object) -> str:
        if scenario == "client_read" and reference == "example/pr/client":
            message = "distinctive-client-read-failure"
            raise secrets.SecretsError(message)
        if scenario == "key_read" and reference == "example/pr/pem":
            message = "distinctive-key-read-failure"
            raise secrets.SecretsError(message)
        return PR_VALUES[reference]

    def fake_mint(*_args: object, **_kwargs: object) -> gh_app_api.Minted:
        message = "distinctive-mint-failure"
        if scenario == "mint_gh_app_error":
            raise gh_app_runtime.GitHubAppError(message)
        raise OSError(message)

    monkeypatch.setattr(secrets, "read", fake_read)
    monkeypatch.setattr(gh_app_api, "mint_token", fake_mint)
    with pytest.raises(Invalid) as caught:
        credentials.github_token(req, refs)
    assert str(caught.value) == f"{BUILD_REFUSAL} (step: {step}; error: {error})"
    assert caught.value.__cause__ is None


def test_issues_app_token(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = ex.host_settings()
    without = settings.credentials[0]
    refs = dataclasses.replace(
        without, issues_app_client_id="v/i/c", issues_app_pem="v/i/p"
    )
    mint_calls: list[tuple[str, dict[str, str]]] = []

    def fake_read(ref: str, **_kwargs: object) -> str:
        return {"v/i/c": "cid", "v/i/p": "pem"}[ref]

    monkeypatch.setattr(secrets, "read", fake_read)

    def fake_mint(
        _env: object,
        *,
        app_id: str,
        pem: str,
        repository: str,
        permissions: dict[str, str],
    ) -> gh_app_api.Minted:
        assert (app_id, pem) == ("cid", "pem")
        mint_calls.append((repository, permissions))
        return gh_app_api.Minted("app-tok", 3600)

    monkeypatch.setattr(gh_app_api, "mint_token", fake_mint)
    configured = dataclasses.replace(settings, credentials=(refs,))
    monkeypatch.setattr(credentials.agent_settings, "load", lambda: configured)
    assert credentials.issues_write_token("example/demo") == "app-tok"
    assert credentials.issues_write_token("example/demo", projects=True) == "app-tok"
    assert mint_calls == [
        ("example/demo", {"issues": "write"}),
        ("example/demo", {"issues": "write", "organization_projects": "write"}),
    ]
    with pytest.raises(Invalid, match="issues App credentials"):
        credentials.issues_token(without, "example/demo")
    monkeypatch.setattr(credentials.agent_settings, "load", lambda: settings)
    with pytest.raises(Invalid, match="issues App credentials"):
        credentials.issues_write_token("example/demo")


def test_issues_write_token_forwards_extra_repositories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = ex.host_settings()
    refs = dataclasses.replace(
        settings.credentials[0],
        issues_app_client_id="v/i/c",
        issues_app_pem="v/i/p",
    )
    configured = dataclasses.replace(settings, credentials=(refs,))

    def fake_read(ref: str, **_kwargs: object) -> str:
        return ref

    monkeypatch.setattr(credentials.agent_settings, "load", lambda: configured)
    monkeypatch.setattr(secrets, "read", fake_read)
    mint_calls: list[tuple[str, tuple[str, ...]]] = []

    def fake_mint(
        _env: object,
        *,
        app_id: str,
        pem: str,
        repository: str,
        permissions: dict[str, str],
        extra_repositories: list[str] | tuple[str, ...] = (),
    ) -> gh_app_api.Minted:
        assert (app_id, pem, permissions) == ("v/i/c", "v/i/p", {"issues": "write"})
        mint_calls.append((repository, tuple(extra_repositories)))
        return gh_app_api.Minted("app-tok", 3600)

    monkeypatch.setattr(gh_app_api, "mint_token", fake_mint)
    got = credentials.issues_write_token(
        "example/parent", extra_repositories=("example/child",)
    )
    assert got == "app-tok"
    assert mint_calls == [("example/parent", ("example/child",))]


def test_requests_write_token_never_falls_back_to_the_issues_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = ex.host_settings()
    issues_only = dataclasses.replace(
        settings.credentials[0], issues_app_client_id="v/i/c", issues_app_pem="v/i/p"
    )
    both = dataclasses.replace(
        issues_only, requests_app_client_id="v/r/c", requests_app_pem="v/r/p"
    )
    values = {"v/r/c": "rid", "v/r/p": "rpem"}

    def fake_read(ref: str, **_kwargs: object) -> str:
        return values[ref]

    monkeypatch.setattr(secrets, "read", fake_read)
    apps: list[str] = []

    def fake_mint(
        _env: object, *, app_id: str, pem: str, repository: str, **_kw: object
    ) -> gh_app_api.Minted:
        apps.append(f"{app_id}:{pem}:{repository}")
        return gh_app_api.Minted("requests-tok", 3600)

    monkeypatch.setattr(gh_app_api, "mint_token", fake_mint)
    monkeypatch.setattr(
        credentials.agent_settings,
        "load",
        lambda: dataclasses.replace(settings, credentials=(issues_only,)),
    )
    with pytest.raises(Invalid, match="requests App credentials"):
        credentials.requests_write_token("example/demo")
    monkeypatch.setattr(
        credentials.agent_settings,
        "load",
        lambda: dataclasses.replace(settings, credentials=(both,)),
    )
    assert credentials.requests_write_token("example/demo") == "requests-tok"
    assert apps == ["rid:rpem:example/demo"]


def test_requests_app_ignores_the_actions_job_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GH_TOKEN", "job-token")
    issues_vault = Mock(return_value="issues-token")
    requests_vault = Mock(return_value="requests-token")
    monkeypatch.setattr(credentials, "issues_write_token", issues_vault)
    monkeypatch.setattr(credentials, "requests_write_token", requests_vault)
    envs: list[object] = []

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        envs.append(kwargs["env"])
        return subprocess.CompletedProcess(argv, 0, "{}")

    monkeypatch.setattr(issue_client.subprocess, "run", run)
    api = issue_client.GitHubClient()
    api.configure("example/demo", app="requests")
    api.rest("POST", "/repos/example/demo/issues", {})

    assert isinstance(envs[0], dict)
    assert envs[0]["GH_TOKEN"] == requests_vault.return_value
    assert (issues_vault.call_count, requests_vault.call_count) == (0, 1)


def test_rest_uses_path_repository_when_configured_for_another(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token_requests: list[tuple[str, bool, tuple[str, ...]]] = []

    def fake_write_token(
        repository: str,
        *,
        projects: bool = False,
        extra_repositories: Sequence[str] = (),
    ) -> str:
        token_requests.append((repository, projects, tuple(extra_repositories)))
        return "app-cred"

    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(credentials, "issues_write_token", fake_write_token)
    monkeypatch.setattr(
        issue_client.subprocess,
        "run",
        Mock(return_value=subprocess.CompletedProcess([], 0, "{}")),
    )
    configured = issue_client.GitHubClient()
    configured.configure(
        "example/private", projects=True, extra_repositories=("example/other",)
    )
    configured.rest("POST", "/repos/example/public/issues/1/comments", {})
    assert token_requests == [("example/public", False, ())]


@pytest.mark.parametrize(
    ("issue_type", "app"),
    [("Decision", "requests"), ("Request", "requests"), ("Task", "issues")],
)
def test_create_issue_picks_the_app_by_issue_type(
    issue_type: str, app: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    apps: list[str] = []

    class Spy(issues.GitHubClient):
        @override
        def configure(
            self,
            repository: str,
            *,
            projects: bool = False,
            app: str = "issues",
            extra_repositories: Sequence[str] = (),
        ) -> None:
            apps.append(app)

        @override
        def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
            return {"visibility": "public", "full_name": "example/demo"}

    monkeypatch.setattr(issues, "GitHubClient", Spy)
    monkeypatch.setattr(issues, "_check_text", Mock())
    issues.create_issue(
        "example/demo", "Title", "Body", issue_type=issue_type, dry_run=True
    )
    assert apps == [app]


REVIEW_VALUES = {
    "example/app/client": "fake-review-client-value",
    "example/app/pem": "fake-review-key-value",
}
REVIEW_ERROR_MARKER = "distinctive-review-token-error"
REVIEW_READ_ERROR = "distinctive-review-read-error"
REVIEW_FAILURES = [
    ("missing_configuration", "configuration", "Invalid"),
    ("client_read", "client id read", REVIEW_READ_ERROR),
    ("key_read", "key read", REVIEW_READ_ERROR),
    ("mint_app_error", "mint", "GitHubAppError"),
    ("mint_os_error", "mint", "OSError"),
]


def refuse_review_token(monkeypatch: pytest.MonkeyPatch, scenario: str) -> None:
    settings = ex.host_settings()
    references = settings.credentials[0]
    request = ex.run_request(
        profile="review", repo="example-owner/example-repo", commit="a" * 40
    )
    if scenario == "missing_configuration":
        settings = dataclasses.replace(
            settings,
            credentials=(dataclasses.replace(references, reviews_app_pem=None),),
        )

    def fake_read(reference: str, **_kwargs: object) -> str:
        if (scenario, reference) in {
            ("client_read", "example/app/client"),
            ("key_read", "example/app/pem"),
        }:
            raise secrets.SecretsError(REVIEW_READ_ERROR)
        return REVIEW_VALUES[reference]

    def fake_mint(*_args: object, **_kwargs: object) -> gh_app_api.Minted:
        if scenario == "mint_app_error":
            raise gh_app_runtime.GitHubAppError(REVIEW_ERROR_MARKER)
        assert scenario == "mint_os_error"
        raise OSError(REVIEW_ERROR_MARKER)

    monkeypatch.setattr(secrets, "read", fake_read)
    monkeypatch.setattr(gh_app_api, "mint_token", fake_mint)
    credentials.review_post_token(request, settings)


@pytest.mark.parametrize(("scenario", "step", "error"), REVIEW_FAILURES)
def test_review_post_refusal_names_failed_step_and_error(
    monkeypatch: pytest.MonkeyPatch, scenario: str, step: str, error: str
) -> None:
    with pytest.raises(Invalid) as caught:
        refuse_review_token(monkeypatch, scenario)
    assert str(caught.value) == (
        f"reviews App token unavailable (step: {step}; error: {error})"
    )


@pytest.mark.parametrize("scenario", [case[0] for case in REVIEW_FAILURES])
def test_review_post_refusal_redacts_secrets_references_and_underlying_message(
    monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    with pytest.raises(Invalid) as caught:
        refuse_review_token(monkeypatch, scenario)
    message = str(caught.value)
    for forbidden in (
        *REVIEW_VALUES.keys(),
        *REVIEW_VALUES.values(),
        REVIEW_ERROR_MARKER,
    ):
        assert forbidden not in message
    assert caught.value.__cause__ is None


@pytest.mark.parametrize(
    "scenario",
    ["client_read", "key_read", "mint_gh_app_error", "mint_os_error"],
)
def test_build_refusal_redacts_secrets_references_and_underlying_message(
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
) -> None:
    refs = ex.pull_requests_app_settings().credentials[0]
    distinctive = "distinctive-underlying-error-marker"

    def fake_read(reference: str, **_kwargs: object) -> str:
        if (scenario == "client_read" and reference == "example/pr/client") or (
            scenario == "key_read" and reference == "example/pr/pem"
        ):
            raise ValueError(distinctive)
        return PR_VALUES[reference]

    def fake_mint(*_args: object, **_kwargs: object) -> gh_app_api.Minted:
        if scenario == "mint_gh_app_error":
            raise gh_app_runtime.GitHubAppError(distinctive)
        raise OSError(distinctive)

    monkeypatch.setattr(secrets, "read", fake_read)
    monkeypatch.setattr(gh_app_api, "mint_token", fake_mint)
    with pytest.raises(Invalid) as caught:
        credentials.github_token(ex.run_request(), refs)
    text = str(caught.value)
    for forbidden in (
        *PR_VALUES.keys(),
        *PR_VALUES.values(),
        distinctive,
    ):
        assert forbidden not in text
    assert caught.value.__cause__ is None


def test_credentials_passes_host_tools_resolve(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    read_resolvers: list[object] = []
    env_resolvers: list[object] = []

    def fake_read(reference: str, *, resolve: object = None) -> str:
        read_resolvers.append(resolve)
        return PR_VALUES[reference]

    def fake_default_env(*, resolve: object = None) -> gh_app_runtime.Env:
        env_resolvers.append(resolve)
        return gh_app_runtime.Env(
            tmp_path, lambda: 1000, secrets.Store, gh_app_runtime.run_openssl
        )

    def fake_mint(*_args: object, **_kwargs: object) -> gh_app_api.Minted:
        return gh_app_api.Minted("tok", 3600)

    monkeypatch.setattr(secrets, "read", fake_read)
    monkeypatch.setattr(gh_app_runtime, "default_env", fake_default_env)
    monkeypatch.setattr(gh_app_api, "mint_token", fake_mint)
    refs = ex.pull_requests_app_settings().credentials[0]
    assert credentials.github_token(ex.run_request(), refs) == "tok"
    assert read_resolvers == [host_tools.resolve, host_tools.resolve]
    assert env_resolvers == [host_tools.resolve]
