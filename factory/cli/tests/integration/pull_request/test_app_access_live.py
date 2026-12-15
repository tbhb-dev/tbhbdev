"""Check repository visibility, issue fields, and Work project access per App.

Each required App (Issues and Requests) runs with its own minted token
(TBHBDEV_LIVE_ISSUES_WRITE_TOKEN and TBHBDEV_LIVE_REQUESTS_WRITE_TOKEN) to
verify visibility of the private test repository, readability of organization
issue fields, and reachability of the Work project.

By the 2026-12-14 ruling, the workflow asks each App only for what its
installation grants (live-issues: issues write, issue-fields read, and
organization-projects write; live-requests: issues write only). The Issues App
therefore reads organization issue fields and reaches the Work project, while
the Requests App sees the private repository as PRIVATE, receives a
Resource not accessible by integration refusal on organization issue fields,
and cannot reach the Work project.

By a 2026-12-14 decision, the webhook relay is used for nothing new and CI does
not test webhook delivery, so the relay part of AC2 is out of scope.
"""

# gazelle:include_pytest_conftest false

import os
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev.content import org_fields
from tbhbdev.content.issue_client import GitHubClient, visibility
from tbhbdev.support.gh_command import GHCommandError

if TYPE_CHECKING:
    from tbhbdev.support.json import Json

PRIVATE_REPO = "tbhb-dev/tbhbdev-testing-private"
OWNER = PRIVATE_REPO.partition("/")[0]
WORK_PROJECTS = (
    "query($owner: String!) { organization(login: $owner) { projectsV2(first: 20, "
    'query: "Work") { nodes { id title } } } }'
)

_TOKEN_ENVS = (
    "TBHBDEV_LIVE_ISSUES_WRITE_TOKEN",
    "TBHBDEV_LIVE_REQUESTS_WRITE_TOKEN",
)
_MISSING = [key for key in _TOKEN_ENVS if not os.environ.get(key)]

pytestmark = pytest.mark.skipif(
    bool(_MISSING),
    reason=f"missing live GitHub settings: {', '.join(_MISSING)}",
)


def _work_project_titles(api: GitHubClient) -> list[str]:
    response = api.graphql(WORK_PROJECTS, {"owner": OWNER})
    data = cast("Json", response["data"])
    projects = cast("Json", cast("Json", data["organization"])["projectsV2"])
    return [
        cast("str", node["title"]) for node in cast("list[Json]", projects["nodes"])
    ]


@pytest.mark.parametrize(
    ("token_env", "can_read_org"),
    [
        pytest.param("TBHBDEV_LIVE_ISSUES_WRITE_TOKEN", True, id="issues"),
        pytest.param("TBHBDEV_LIVE_REQUESTS_WRITE_TOKEN", False, id="requests"),
    ],
)
def test_app_token_access(
    token_env: str,
    can_read_org: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (
        os.environ["TBHBDEV_LIVE_ISSUES_WRITE_TOKEN"]
        != os.environ["TBHBDEV_LIVE_REQUESTS_WRITE_TOKEN"]
    )
    monkeypatch.setenv("GH_TOKEN", os.environ[token_env])
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    api = GitHubClient()
    assert visibility(api, PRIVATE_REPO) == "PRIVATE"
    if can_read_org:
        fields = org_fields.org_field_specs(api, OWNER)
        assert {"ID", "Priority", "Readiness"} <= set(fields)
        assert "Work" in _work_project_titles(api)
    else:
        with pytest.raises(GHCommandError) as caught:
            org_fields.org_field_specs(api, OWNER)
        assert "Resource not accessible by integration" in caught.value.stderr
        assert "Work" not in _work_project_titles(api)
