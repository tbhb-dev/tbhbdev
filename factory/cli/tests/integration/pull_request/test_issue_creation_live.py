"""Create, read, transition, and clean up issues on GitHub.

The suite skips unless every setting below is present: TBHBDEV_LIVE_ISSUES_BOT
and TBHBDEV_LIVE_REQUESTS_BOT name the App bot logins, GH_TOKEN reads the
private repository and Work project, and TBHBDEV_LIVE_ISSUES_WRITE_TOKEN and
TBHBDEV_LIVE_REQUESTS_WRITE_TOKEN are the two App write tokens. Bazel passes
them through --test_env. For a direct pytest run, pass --noconftest to retain
the real host configuration.
"""

# gazelle:include_pytest_conftest false

import json
import os
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast
from uuid import uuid4
lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.agent import credentials
from tbhbdev.content import issues, org_fields
from tbhbdev.content.issue import native_status
from tbhbdev.content.issue_client import GitHubClient, IssueRef, visibility
from tbhbdev.issue_check import issue_type_name
from tbhbdev.pull_request import issue_creation
from tbhbdev.support import gh_command

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tbhbdev.support.json import Json

PRIVATE_REPO = "tbhb-dev/tbhbdev-testing-private"
OWNER, REPO = PRIVATE_REPO.split("/")
ISSUE_PLACEMENT = """query($issue: ID!) { node(id: $issue) { ... on Issue {
  repository { nameWithOwner visibility }
  projectItems(first: 100) { nodes { project { title }
    fieldValueByName(name: "Status") {
      ... on ProjectV2ItemFieldSingleSelectValue { name }
    }
  } }
} } }"""

REQUIRED_SETTINGS = (
    "TBHBDEV_LIVE_ISSUES_BOT",
    "TBHBDEV_LIVE_REQUESTS_BOT",
    "GH_TOKEN",
    "TBHBDEV_LIVE_ISSUES_WRITE_TOKEN",
    "TBHBDEV_LIVE_REQUESTS_WRITE_TOKEN",
)
MISSING_SETTINGS = [name for name in REQUIRED_SETTINGS if not os.environ.get(name)]

pytestmark = pytest.mark.skipif(
    bool(MISSING_SETTINGS),
    reason="missing live GitHub settings: " + ", ".join(MISSING_SETTINGS),
)


@pytest.fixture
def private_issue(
    app: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> Iterator[str]:
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    # The write tokens come from the settings, in place of the host vault. The
    # private issue command validates agent attribution but does not post the
    # trailer.
    mocker.patch.object(issue_creation.close, "trailer", autospec=True)
    mocker.patch.object(
        credentials,
        "issues_write_token",
        autospec=True,
        return_value=os.environ["TBHBDEV_LIVE_ISSUES_WRITE_TOKEN"],
    )
    mocker.patch.object(
        credentials,
        "requests_write_token",
        autospec=True,
        return_value=os.environ["TBHBDEV_LIVE_REQUESTS_WRITE_TOKEN"],
    )
    # Keep GH_TOKEN as a read credential for every case.
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert visibility(GitHubClient(), PRIVATE_REPO) == "PRIVATE"
    title = f"Check private issue integration {uuid4().hex}"
    since = (datetime.now(UTC) - timedelta(minutes=1)).isoformat(timespec="seconds")
    yield title
    # The create can write the issue and then fail while assigning fields or Work.
    reply = gh_command.run(
        [
            "gh",
            "api",
            "--method",
            "GET",
            "--paginate",
            "--slurp",
            f"/repos/{PRIVATE_REPO}/issues",
            "-f",
            "state=open",
            "-f",
            f"since={since}",
        ],
        stdin="",
        timeout=30,
    )
    for page in json.loads(reply.stdout):
        for issue in page:
            if issue["title"] == title and "pull_request" not in issue:
                api = GitHubClient()
                api.configure(PRIVATE_REPO, app=app.lower())
                ref = IssueRef(OWNER, REPO, issue["number"])
                closed = api.rest("PATCH", ref.path, {"state": "closed"})
                assert closed["state"] == "closed", ref.issue_id


def _create(
    title: str, kind: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> tuple[IssueRef, str]:
    route_sections = {
        "Problem": (
            "## Acceptance criteria\n\n"
            "- AC1: The issue appears in the private repository.\n\n"
        ),
        "Decision": (
            "## Options\n\n- Read the issue through REST\n"
            "- Read the issue through GraphQL\n\n"
        ),
    }
    body = (
        "## Outcome\n\nVerify issue creation in a private repository.\n\n"
        f"{route_sections.get(kind, '')}"
        "## Verification\n\n- V1: Read the issue from GitHub.\n"
    )
    path = tmp_path / "issue.md"
    path.write_text(body, encoding="utf-8")
    options = ["--field", "Readiness=Ready", "--json"] if kind == "Chore" else []
    status = issue_creation.main(
        [
            "--repo",
            PRIVATE_REPO,
            "--type",
            kind,
            "--title",
            title,
            "--body-file",
            str(path),
            *options,
        ],
        "tbhbdev issue",
    )
    captured = capsys.readouterr()
    assert status == 0, captured.err
    if kind == "Chore":
        receipt = json.loads(captured.out)
        assert receipt["status"] == "completed"
        repository, _, number = receipt["issue_id"].partition("#")
        assert repository == PRIVATE_REPO
    else:
        url, number = captured.out.splitlines()
        assert url == f"https://github.com/{PRIVATE_REPO}/issues/{number}"
    return IssueRef(OWNER, REPO, int(number)), body


def _check_issue_placement(
    api: GitHubClient,
    ref: IssueRef,
    node_id: object,
    expected_projects: tuple[str, ...],
) -> None:
    response = api.graphql(ISSUE_PLACEMENT, {"issue": node_id})
    node = cast("Json", cast("Json", response["data"])["node"])
    assert node["repository"] == {
        "nameWithOwner": PRIVATE_REPO,
        "visibility": "PRIVATE",
    }
    items = cast("list[Json]", cast("Json", node["projectItems"])["nodes"])
    projects = tuple(cast("Json", item["project"])["title"] for item in items)
    assert projects == expected_projects
    fields = org_fields.read_org_fields(ref, client=api)
    if "Work" in expected_projects:
        assert items[0]["fieldValueByName"] == {"name": "Backlog"}
        priority = org_fields.org_field_specs(api, OWNER)["Priority"]
        offered = [option["name"] for option in cast("list[Json]", priority["options"])]
        # The default Priority comes from the options the Issues App can set.
        assert fields["Priority"].value in offered
        assert fields["Readiness"].value == "Ready"
        # Creation leaves the native status unset, which reads as Backlog.
        assert native_status.read_status(api, ref) in {None, "Backlog"}
        issues.move_issue(ref, "Todo", "Verify the private issue transition.")
        assert native_status.read_status(api, ref) == "Todo"
    else:
        assert "ID" not in fields


@pytest.mark.parametrize(
    ("case", "app"),
    [
        pytest.param(("Chore", ("Work",)), "ISSUES", id="chore"),
        pytest.param(("Problem", ()), "ISSUES", id="problem"),
        pytest.param(("Decision", ()), "REQUESTS", id="decision"),
    ],
)
def test_private_issue_route(
    case: tuple[str, tuple[str, ...]],
    app: str,
    private_issue: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    kind, expected_projects = case
    bots = {
        name: os.environ[f"TBHBDEV_LIVE_{name}_BOT"] for name in ("ISSUES", "REQUESTS")
    }
    assert bots["ISSUES"] != bots["REQUESTS"]
    ref, body = _create(private_issue, kind, tmp_path, capsys)
    api = GitHubClient()
    current = api.rest("GET", ref.path)
    author = cast("Json", current["user"])
    assert (author["login"], author["type"]) == (bots[app], "Bot")
    assert current["title"] == private_issue
    assert cast("str", current["body"]).startswith(body.rstrip())
    assert issue_type_name(current) == kind
    _check_issue_placement(api, ref, current["node_id"], expected_projects)


@pytest.mark.parametrize("app", ["ISSUES"])
def test_private_issue_close_not_planned(
    private_issue: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ref, _ = _create(private_issue, "Chore", tmp_path, capsys)
    issues.close_issue(ref, "not-planned")
    api = GitHubClient()
    closed = api.rest("GET", ref.path)
    assert closed["state"] == "closed"
    assert closed["state_reason"] == "not_planned"
    assert native_status.read_status_and_reason(api, ref) == (
        "Not planned",
        "NOT_PLANNED",
    )
    assert native_status.read_project_status(api, str(closed["node_id"])) == (
        "Not planned"
    )
