import subprocess
from typing import override
from unittest.mock import Mock

import pytest

from tbhbdev.agent import credentials as agent_credentials
from tbhbdev.content import issue_client, issues


def test_requests_app_ignores_the_actions_job_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GH_TOKEN", "job-token")
    issues_vault = Mock(return_value="issues-token")
    requests_vault = Mock(return_value="requests-token")
    monkeypatch.setattr(agent_credentials, "issues_write_token", issues_vault)
    monkeypatch.setattr(agent_credentials, "requests_write_token", requests_vault)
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
            self, repository: str, *, projects: bool = False, app: str = "issues"
        ) -> None:
            apps.append(app)

        @override
        def rest(
            self, method: str, path: str, payload: issues.Json | None = None
        ) -> issues.Json:
            return {"visibility": "public", "full_name": "example/demo"}

    monkeypatch.setattr(issues, "GitHubClient", Spy)
    monkeypatch.setattr(issues, "_check_text", Mock())
    issues.create_issue(
        "example/demo", "Title", "Body", issue_type=issue_type, dry_run=True
    )
    assert apps == [app]
