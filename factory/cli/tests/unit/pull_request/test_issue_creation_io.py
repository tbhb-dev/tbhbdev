# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Exercise issue creation argument and draft validation."""

import argparse
import json
import shutil
import subprocess
from typing import cast
lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture, MockType

from tbhbdev.content import issue_client
from tbhbdev.pull_request import issue_creation
from tbhbdev.support import tools, vale
from tbhbdev.testing.fixtures import issue_lifecycle
lazy from tbhbdev.support.json import Json

create_args = issue_lifecycle.create_args

_REPO = "tbhb-dev/tbhbdev"
_PROG = "tbhbdev issue"
_STYLES = vale.PACKAGED / vale.PACKAGED_STYLES
_HAS_VALE = shutil.which("vale") is not None and (_STYLES / "tbhbdev").is_dir()


class PublicRepository:
    """Answer the repository lookup of a dry run."""

    def configure(self, _repo: str, **_options: object) -> None:
        """Accept the repository settings."""

    def rest(self, _method: str, _path: str) -> dict[str, str]:
        """Describe the public repository."""
        return {"full_name": _REPO, "visibility": "public"}


@pytest.mark.skipif(not _HAS_VALE, reason="vale or the repository rules are missing")
@pytest.mark.parametrize(
    "case",
    [
        ("Readers get reports.", ""),
        ("Readers get reports; they send.", "vale tbhbdev.Semicolons"),
    ],
)
def test_create_dry_run_runs_real_vale_from_the_installed_config(
    case: tuple[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sentence, refusal = case
    # An installed wheel carries the styles; the working directory has no checkout.
    # A small .vale.ini stands in for the pinned one, whose style packages sync
    # over the network.
    packaged = tmp_path / "packaged"
    shutil.copytree(_STYLES, packaged / vale.STYLES)
    (packaged / vale.VALE_INI).write_text(
        "StylesPath = .vale\nVocab = project, tbhbdev\n"
        "[*.md]\nBasedOnStyles = tbhbdev\n",
        encoding="utf-8",
    )
    (packaged / vale.PACKAGED_PINS).write_text("[tools]\n", encoding="utf-8")
    mocker.patch.object(vale, "installed_root", autospec=True, return_value=packaged)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    mocker.patch.object(
        tools, "find_tool", autospec=True, return_value=str(shutil.which("vale"))
    )
    mocker.patch.object(
        issue_client, "vale_errors", autospec=True, side_effect=vale.errors
    )
    mocker.patch(
        "tbhbdev.pull_request.issue_creation.GitHubClient",
        autospec=True,
        return_value=PublicRepository(),
    )
    mocker.patch.object(issue_creation, "_org_values", autospec=True, return_value={})
    mocker.patch("tbhbdev.content.issues._scan", autospec=True, return_value=None)
    mocker.patch.object(issue_creation.close, "trailer", autospec=True)
    mocker.patch.object(issue_creation.close, "validate_issue", autospec=True)
    body = tmp_path / "markdown.md"
    body.write_text(f"# Report\n\n## Outcome\n\n{sentence}\n", encoding="utf-8")
    args = [
        f"--repo={_REPO}",
        "--type=Change",
        "--title=Send reports to readers",
        "--body-file",
        str(body),
        "--dry-run",
    ]
    assert issue_creation.main(args, _PROG) == (1 if refusal else 0)
    assert refusal in capsys.readouterr().err


@pytest.mark.parametrize(
    ("options", "expected"),
    [(["P0", "P1"], "P1"), (["High", "Low"], "Low"), ([], "Low")],
)
def test_default_priority_is_an_offered_option(
    options: list[str], expected: str
) -> None:
    spec: Json = {"options": [{"name": name} for name in options]}
    assert issue_creation.default_priority({"Priority": spec}) == expected


@pytest.mark.parametrize(
    "case",
    [
        ("# \n", "Markdown must start with a nonempty level-one ATX heading", []),
        ("---\nrelates_to: []\n# Report\n", "unterminated frontmatter", ["--dry-run"]),
        ("---\n- one\n---\n# Report\n", "must be a mapping", ["--dry-run"]),
    ],
)
def test_create_refuses_invalid_markdown_before_contacting_github(
    tmp_path: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, list[str]],
) -> None:
    text, message, flags = case
    github = mocker.patch.object(issue_creation, "GitHubClient", autospec=True)
    body = tmp_path / "body.md"
    body.write_text(text, encoding="utf-8")
    args = [f"--repo={_REPO}", "--type=Chore", "--title=Report", f"--body-file={body}"]
    assert issue_creation.main([*args, *flags], _PROG) == 1
    assert message in capsys.readouterr().err
    github.assert_not_called()


@pytest.mark.usefixtures("create_args")
@pytest.mark.parametrize(
    "lookup", ["match", "missing project", "missing field", "different option"]
)
def test_retry_of_completed_legacy_create_checks_the_saved_digest(
    mocker: MockerFixture, lookup: str
) -> None:
    api = mocker.create_autospec(issue_client.GitHubClient, instance=True)
    api.rest.side_effect = [{"number": 7}, {"node_id": "I_7"}]
    options = [{"id": "OLD" if lookup == "different option" else "BACKLOG"}]
    field = (
        None if lookup == "missing field" else {"id": "F_STATUS", "options": options}
    )
    node = None if lookup == "missing project" else {"title": "Work", "field": field}
    api.graphql.side_effect = [
        {"data": {"addProjectV2ItemById": {"item": {"id": "ITEM"}}}},
        dict[str, object](),
        {"data": {"node": node}},
    ]
    journal = issue_creation.issue_journal.IssueJournal()
    key = issue_lifecycle.REQUEST
    payload: Json = {"body": "Report"}
    request = (api, _REPO, payload, _PROG)
    fields: dict[str, Json] = {"F_STATUS": {"singleSelectOptionId": "BACKLOG"}}
    create = issue_creation.issue_create.create_issue
    with journal.request(key):
        issue = create(request, ("PVT_work", fields))
        previous = journal.receipt(key)
        assert previous is not None
        if lookup == "match":
            assert create(request, ("PVT_work", None)) == issue
            resumed = journal.receipt(key)
            assert resumed is not None
            assert resumed.completed_steps == ("create_issue", "add_to_project")
            assert resumed.revisions == previous.revisions
        else:
            with pytest.raises(
                issue_creation.issue_journal.JournalConflict,
                match="reused with different input",
            ):
                create(request, ("PVT_work", None))
            assert journal.receipt(key) == previous
    assert api.rest.call_count == 2


def test_create_refuses_missing_work_project(
    create_args: list[str],
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    github = mocker.patch.object(
        issue_creation, "GitHubClient", autospec=True
    ).return_value
    github.rest.return_value = {"full_name": _REPO, "visibility": "public"}
    replies: list[Json] = [
        {"data": {"organization": {"issueFields": {"nodes": []}}}},
        {"data": {"organization": {"projectsV2": {"nodes": [{"title": "Other"}]}}}},
    ]
    github.graphql.side_effect = replies
    assert issue_creation.main(create_args, _PROG) == 1
    assert "no Work project" in capsys.readouterr().err
    github.rest.assert_called_once_with("GET", f"/repos/{_REPO}")


@pytest.mark.parametrize(
    ("flags", "message"),
    [
        (["--repo", "example/demo", "--status", "Todo"], "require --repo"),
        (["--field", "Priority"], "expected NAME=VALUE"),
        (["--field", "Work status=Todo"], "use --status"),
    ],
)
def test_create_refuses_invalid_options(
    create_args: list[str],
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
    message: str,
) -> None:
    with pytest.raises(SystemExit, match=r"^2$"):
        issue_creation.main([*create_args, *flags], _PROG)
    assert message in capsys.readouterr().err


@pytest.mark.usefixtures("create_args")
def test_markdown_draft_of_a_type_without_a_schema_is_not_linted(
    capsys: pytest.CaptureFixture[str],
) -> None:
    lint = cast("MockType", issue_creation.close.vet.lint)
    args = argparse.Namespace(type="Request", parent=None, title="Pick a queue")
    issue_creation.close.validate_issue(args, "# Pick a queue\n")
    assert capsys.readouterr().err == "no schema check for type Request\n"
    lint.assert_not_called()


def _graphql_stub(payload: Json, values: dict[str, str]) -> Json:
    q, vars_ = cast("str", payload["query"]), cast("Json", payload["variables"])
    specs = (
        ("F_ID", "ID", "TEXT", ()),
        ("F_READY", "Readiness", "SINGLE_SELECT", ("Draft",)),
        ("F_PRIO", "Priority", "SINGLE_SELECT", ("Low",)),
    )
    if "issueFields(" in q:
        nodes = [
            {
                "id": i,
                "name": n,
                "dataType": k,
                "visibility": "ALL",
                "options": [{"id": f"O_{v}", "name": v} for v in o],
            }
            for i, n, k, o in specs
        ]
        return {"data": {"organization": {"issueFields": {"nodes": nodes}}}}
    if "projectsV2" in q:
        proj = [{"id": "PVT_work", "title": "Work"}]
        return {"data": {"organization": {"projectsV2": {"nodes": proj}}}}
    if "addProjectV2ItemById" in q:
        return {"data": {"addProjectV2ItemById": {"item": {"id": "ITEM"}}}}
    if "setIssueFieldValue" in q:
        names = {i: n for i, n, _, _ in specs}
        for sent in cast("list[Json]", vars_["fields"]):
            val = cast("str", sent.get("textValue") or sent.get("singleSelectOptionId"))
            values[names[cast("str", sent["fieldId"])]] = val.removeprefix("O_")
        return {"updated": True}
    nodes = [
        {"text" if n == "ID" else "selected": v, "field": {"name": n}}
        for n, v in values.items()
    ]
    return {"data": {"repository": {"issue": {"issueFieldValues": {"nodes": nodes}}}}}


def _dispatch_blocked_by(
    argv: list[str],
    method: str,
    payload: Json | None,
    issue: Json,
    fail_link: list[bool],
) -> subprocess.CompletedProcess[str]:
    summary = cast("Json", issue.get("issue_dependencies_summary", {}))
    linked = bool(summary.get("total_blocked_by"))
    if method == "GET":
        epic_url = "https://api.github.com/repos/tbhb-dev/tbhbdev/issues/2645"
        items = [{"id": 26450, "url": epic_url}] if linked else []
        return subprocess.CompletedProcess(argv, 0, json.dumps(items), "")
    if fail_link[0]:
        err = "gh: Resource not accessible by integration (HTTP 403)\n"
        return subprocess.CompletedProcess(argv, 1, "", err)
    if linked:
        err = "gh: Validation Failed (HTTP 422)\n"
        return subprocess.CompletedProcess(argv, 1, "", err)
    assert payload == {"issue_id": 26450}
    issue["issue_dependencies_summary"] = {"blocked_by": 1, "total_blocked_by": 1}
    return subprocess.CompletedProcess(argv, 0, "{}", "")


def _dispatch_gh(
    argv: list[str],
    payload: Json | None,
    state: tuple[Json, dict[str, str], dict[str, Json]],
    fail_link: list[bool],
) -> subprocess.CompletedProcess[str]:
    method, path = argv[3], argv[4]
    issue, values, routes = state
    if path == "/repos/tbhb-dev/tbhbdev/issues/2645/sub_issues":
        if fail_link[0]:
            err = "gh: Resource not accessible by integration (HTTP 403)\n"
            return subprocess.CompletedProcess(argv, 1, "", err)
        assert payload == {"sub_issue_id": 70}
        url = "https://api.github.com/repos/tbhb-dev/tbhbdev/issues/2645"
        issue["parent_issue_url"] = url
        return subprocess.CompletedProcess(argv, 0, "{}", "")
    if path.split("?")[0].endswith("/issues/7/dependencies/blocked_by"):
        return _dispatch_blocked_by(argv, method, payload, issue, fail_link)
    if path == "/repos/tbhb-dev/work-private/issues" and method == "POST":
        assert payload is not None
        labels = [{"name": n} for n in cast("list[str]", payload["labels"])]
        issue.update(payload, number=7, id=70, node_id="I_7", labels=labels)
        issue["type"] = {"name": payload["type"]}
        return subprocess.CompletedProcess(argv, 0, '{"number": 7}', "")
    if path == "/repos/tbhb-dev/work-private/issues/7":
        return subprocess.CompletedProcess(argv, 0, json.dumps(issue), "")
    out = (
        _graphql_stub(cast("Json", payload), values)
        if path == "graphql"
        else routes[path]
    )
    return subprocess.CompletedProcess(argv, 0, json.dumps(out), "")


def _stub_cross_repo_gh(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, *, fail_link: list[bool]
) -> tuple[list[tuple[str, bool, tuple[str, ...]]], list[tuple[str, str, str | None]]]:
    token_requests: list[tuple[str, bool, tuple[str, ...]]] = []
    sent_writes: list[tuple[str, str, str | None]] = []
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setenv("GH_TOKEN", "caller-read")

    def fake_token(
        repo: str, *, projects: bool = False, extra_repositories: tuple[str, ...] = ()
    ) -> str:
        token_requests.append((repo, projects, tuple(extra_repositories)))
        return "cross-repo-token" if extra_repositories else f"token:{repo}"

    mocker.patch(
        "tbhbdev.agent.credentials.issues_write_token",
        autospec=True,
        side_effect=fake_token,
    )
    priv, pub = "tbhb-dev/work-private", "tbhb-dev/tbhbdev"
    epic: Json = {
        "id": 26450,
        "state": "open",
        "type": {"name": "Epic"},
        "url": f"https://api.github.com/repos/{pub}/issues/2645",
    }
    routes: dict[str, Json] = {
        f"/repos/{priv}": {"full_name": priv, "visibility": "private"},
        f"/repos/{pub}": {"full_name": pub, "visibility": "public"},
        f"/repos/{pub}/issues/2645": epic,
        f"/repos/{pub}/issues/2645/dependencies/blocked_by?per_page=100": cast(
            "Json", cast("object", [])
        ),
    }
    state: tuple[Json, dict[str, str], dict[str, Json]] = ({}, {}, routes)

    def run(
        argv: list[str], *, env: dict[str, str] | None = None, **kw: object
    ) -> subprocess.CompletedProcess[str]:
        raw = cast("str", kw.get("input", ""))
        payload = cast("Json | None", json.loads(raw)) if raw else None
        q = cast("str", payload.get("query", "")) if payload else ""
        if argv[3] != "GET" and not (argv[4] == "graphql" and "mutation" not in q):
            sent_writes.append((argv[3], argv[4], (env or {}).get("GH_TOKEN")))
        return _dispatch_gh(argv, payload, state, fail_link)

    mocker.patch.object(subprocess, "run", autospec=True, side_effect=run)
    return token_requests, sent_writes


def _priv_args(create_args: list[str]) -> list[str]:
    parent = "--parent=tbhb-dev/tbhbdev#2645"
    return ["--repo=tbhb-dev/work-private", *create_args[1:], parent]


def test_private_create_links_public_parent_with_both_repo_tokens(
    create_args: list[str],
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    reqs, writes = _stub_cross_repo_gh(mocker, monkeypatch, fail_link=[False])
    assert issue_creation.main(_priv_args(create_args), _PROG) == 0
    receipt = cast("Json", json.loads(capsys.readouterr().out))
    assert (receipt["status"], receipt["pending_steps"]) == ("completed", [])
    priv, pub = "tbhb-dev/work-private", "tbhb-dev/tbhbdev"
    assert reqs == [(priv, True, ()), (pub, False, (priv,))]
    tok = f"token:{priv}"
    assert [w[2] for w in writes] == [tok, tok, "cross-repo-token", tok]


@pytest.mark.parametrize("strand_parent", [False, True])
def test_failed_link_parent_and_replay_with_restored_parent(
    create_args: list[str],
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    strand_parent: bool,
) -> None:
    fail_link = [True]
    _stub_cross_repo_gh(mocker, monkeypatch, fail_link=fail_link)
    args = _priv_args(create_args)
    assert issue_creation.main(args, _PROG) == 1
    assert "link_parent" in capsys.readouterr().out
    journal = issue_creation.issue_journal.IssueJournal()
    parent_req = f"{issue_lifecycle.REQUEST}:parent:tbhb-dev/work-private#7"
    if strand_parent:
        with journal.request(parent_req):
            journal.reserve("digest", ["link_sub_issue"], "tbhb-dev/tbhbdev#2645")
    fail_link[0] = False
    if strand_parent:
        p = issue_creation.IssueRef("tbhb-dev", "tbhbdev", 2645)
        c = issue_creation.IssueRef("tbhb-dev", "work-private", 7)
        issue_creation.content.link_sub_issue(p, c)
    else:
        cmd = ["issue", "link-sub", "tbhb-dev/tbhbdev#2645", "tbhb-dev/work-private#7"]
        assert issue_creation.close.main(cmd, "tbhbdev") == 0
        capsys.readouterr()
    assert issue_creation.main(args, _PROG) == 0
    replayed = cast("Json", json.loads(capsys.readouterr().out))
    assert (replayed["status"], replayed["pending_steps"]) == ("completed", [])
    if strand_parent:
        saved = journal.receipt(parent_req)
        assert saved is not None
        assert not saved.pending_steps
    assert not [
        p
        for p in journal.root.glob("issue-*.json")
        if json.loads(p.read_text()).get("active_request_id")
    ]
    with journal.request("other-request"):
        journal.reserve("other-digest", ["step"], "tbhb-dev/tbhbdev#2645")


def test_private_create_links_public_blocker_with_both_repo_tokens(
    create_args: list[str],
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    reqs, writes = _stub_cross_repo_gh(mocker, monkeypatch, fail_link=[False])
    args = [
        "--repo=tbhb-dev/work-private",
        *create_args[1:],
        "--blocked-by=tbhb-dev/tbhbdev#2645",
    ]
    assert issue_creation.main(args, _PROG) == 0
    receipt = cast("Json", json.loads(capsys.readouterr().out))
    assert (receipt["status"], receipt["pending_steps"]) == ("completed", [])
    priv, pub = "tbhb-dev/work-private", "tbhb-dev/tbhbdev"
    assert reqs == [(priv, True, ()), (priv, False, (pub,))]
    tok = f"token:{priv}"
    assert [w[2] for w in writes] == [tok, tok, tok, "cross-repo-token"]


@pytest.mark.parametrize("strand_blocker", [False, True])
def test_failed_link_blocker_and_replay_with_restored_blocker(
    create_args: list[str],
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    strand_blocker: bool,
) -> None:
    fail_link = [True]
    _stub_cross_repo_gh(mocker, monkeypatch, fail_link=fail_link)
    args = [
        "--repo=tbhb-dev/work-private",
        *create_args[1:],
        "--blocked-by=tbhb-dev/tbhbdev#2645",
    ]
    assert issue_creation.main(args, _PROG) == 1
    assert "link_blocker" in capsys.readouterr().out
    journal = issue_creation.issue_journal.IssueJournal()
    blocker_req = f"{issue_lifecycle.REQUEST}:blocker:tbhb-dev/tbhbdev#2645"
    if strand_blocker:
        with journal.request(blocker_req):
            journal.reserve("digest", ["link_dependency"], "tbhb-dev/work-private#7")
    fail_link[0] = False
    if strand_blocker:
        b = issue_creation.IssueRef("tbhb-dev", "work-private", 7)
        r = issue_creation.IssueRef("tbhb-dev", "tbhbdev", 2645)
        issue_creation.content.link_dependency(b, r)
    else:
        cmd = [
            "issue",
            "block",
            "tbhb-dev/work-private#7",
            "--by",
            "tbhb-dev/tbhbdev#2645",
        ]
        assert issue_creation.close.main(cmd, "tbhbdev") == 0
        capsys.readouterr()
    assert issue_creation.main(args, _PROG) == 0
    replayed = cast("Json", json.loads(capsys.readouterr().out))
    assert (replayed["status"], replayed["pending_steps"]) == ("completed", [])
    if strand_blocker:
        saved = journal.receipt(blocker_req)
        assert saved is not None
        assert not saved.pending_steps
    assert not [
        p
        for p in journal.root.glob("issue-*.json")
        if json.loads(p.read_text()).get("active_request_id")
    ]
    with journal.request("other-request"):
        journal.reserve("other-digest", ["step"], "tbhb-dev/work-private#7")
