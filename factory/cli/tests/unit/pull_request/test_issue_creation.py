# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for `tbhbdev issue create` on the public repository."""

import argparse
import json
from typing import cast
from uuid import UUID
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture, MockType

from tbhbdev import issue_check
from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.issue import command as issue
from tbhbdev.pull_request import issue_creation
from tbhbdev.support.gh_command import GHCommandError
from tbhbdev.testing.fixtures import issue_lifecycle as issue_fixtures
from tbhbdev.testing.fixtures.issue_lifecycle import REPO as _REPO
from tbhbdev.testing.fixtures.issue_lifecycle import REQUEST as _REQUEST
lazy from tbhbdev.content.issue_client import IssueRef
lazy from tbhbdev.support.json import Json

create_args = issue_fixtures.create_args

_CLIENT = "tbhbdev.pull_request.issue_creation.GitHubClient"
_PROG = "tbhbdev issue"
_FIELDS: dict[str, tuple[str, str, list[str]]] = {
    "ID": ("F_ID", "TEXT", []),
    "Readiness": (
        "F_READY",
        "SINGLE_SELECT",
        ["Draft", "Needs info", "Parked", "Ready"],
    ),
    "Priority": ("F_PRIO", "SINGLE_SELECT", ["High", "Low"]),
}


class FakeGitHub:
    """Answer the REST and GraphQL calls of an issue create in memory."""

    def __init__(self) -> None:
        self.repo = _REPO
        self.visibility = "public"
        self.unreachable = False
        self.apps: list[str] = []
        self.calls: list[str] = []
        self.issue: Json = {}
        self.issue_overrides: Json = {}
        self.fields = _FIELDS.copy()
        self.values: dict[str, str] = {}
        self.work_status: str | None = None
        self.issue_status: str | None = None
        self.fail_set = False
        self.stale_id: str | None = None
        self.item_project = "PVT_work"
        self.work_title = "Work"
        self.work_options = ["Backlog", "Todo"]

    def configure(self, _repo: str, *, app: str = "issues", **_kwargs: object) -> None:
        """Record the writing App like the real client."""
        self.apps.append(app)

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        self.calls.append(f"{method} {path.removeprefix(f'/repos/{self.repo}')}")
        if self.unreachable:
            raise GHCommandError(
                1, ["gh", "api"], "", "error connecting to api.github.com\n"
            )
        if path == f"/repos/{self.repo}":
            return {"full_name": self.repo, "visibility": self.visibility}
        if path.endswith("/issues/3"):
            return {"type": {"name": "Feature"}}
        if path.endswith("/issues/2645"):
            return {"id": 26450, "state": "open", "type": {"name": "Epic"}}
        if path.endswith("/issues/2645/sub_issues"):
            assert method == "POST"
            assert payload == {"sub_issue_id": self.issue["id"]}
            parent_path = path.removesuffix("/sub_issues")
            self.issue["parent_issue_url"] = f"https://api.github.com{parent_path}"
            return {}
        if method == "POST":
            assert payload is not None
            self.issue = {
                **payload,
                "number": 7,
                "id": 70,
                "node_id": "I_7",
                "type": {"name": payload["type"]},
                "labels": [
                    {"name": name} for name in cast("list[str]", payload["labels"])
                ],
            }
            return {"number": 7}
        return {**self.issue, **self.issue_overrides}

    def graphql(self, query: str, variables: Json) -> Json:
        handlers = {
            "setIssueFieldValue": self._set_fields,
            "issueFieldValues": self._read_fields,
            "issueFields(": self._declared,
            "planningStatuses": self._planning_statuses,
            "setIssueStatus": self._set_issue_status,
            "projectsV2": self._work_project,
            "addProjectV2ItemById": self._add_item,
            "updateProjectV2ItemFieldValue": self._set_status,
            "projectItems": self._read_status,
        }
        return next(h for marker, h in handlers.items() if marker in query)(variables)

    def _planning_statuses(self, _variables: Json) -> Json:
        names = ("Draft", "Backlog", "Todo", "In progress", "In review")
        nodes = [{"id": f"PS_{name}", "name": name} for name in names]
        return {"data": {"organization": {"planningStatuses": {"nodes": nodes}}}}

    def _set_issue_status(self, variables: Json) -> Json:
        self.issue_status = cast("str", variables["status"]).removeprefix("PS_")
        return {}

    def _read_status(self, _variables: Json) -> Json:
        item = {"project": {"id": self.item_project}}
        return {"data": {"node": {"projectItems": {"nodes": [item]}}}}

    def _add_item(self, _variables: Json) -> Json:
        self.calls.append("add item")
        return {"data": {"addProjectV2ItemById": {"item": {"id": "ITEM"}}}}

    def _set_status(self, variables: Json) -> Json:
        assert variables["field"] == "F_STATUS"
        option = cast("str", cast("Json", variables["value"])["singleSelectOptionId"])
        self.work_status = option.removeprefix("WORK_")
        return {}

    def _set_fields(self, variables: Json) -> Json:
        if self.fail_set:
            self.fail_set = False
            message = "GitHub is unavailable"
            raise RuntimeError(message)
        names = {spec[0]: name for name, spec in self.fields.items()}
        for sent in cast("list[Json]", variables["fields"]):
            name = names[cast("str", sent["fieldId"])]
            value = sent.get("textValue") or sent.get("singleSelectOptionId")
            self.values[name] = cast("str", value).removeprefix("O_")
        if "Todo" in self.values.values() and "Ready" not in self.values.values():
            message = "Readiness must be Ready for this Work status"
            raise RuntimeError(message)
        return {}

    def _read_fields(self, _variables: Json) -> Json:
        values = {**self.values, "ID": self.stale_id or self.values["ID"]}
        nodes = [
            {("text" if name == "ID" else "selected"): value, "field": {"name": name}}
            for name, value in values.items()
        ]
        return {
            "data": {"repository": {"issue": {"issueFieldValues": {"nodes": nodes}}}}
        }

    def _declared(self, _variables: Json) -> Json:
        nodes = [
            {"id": id_, "name": name, "dataType": kind, "visibility": "ALL"}
            | {"options": [{"id": f"O_{o}", "name": o} for o in options]}
            for name, (id_, kind, options) in self.fields.items()
        ]
        return {"data": {"organization": {"issueFields": {"nodes": nodes}}}}

    def _work_project(self, _variables: Json) -> Json:
        options = [{"id": f"WORK_{name}", "name": name} for name in self.work_options]
        status = {"id": "F_STATUS", "name": "Status", "options": options}
        fields: Json = {"nodes": [{"name": "Readiness"}, status]}
        project = {"id": "PVT_work", "title": self.work_title, "fields": fields}
        return {"data": {"organization": {"projectsV2": {"nodes": [project]}}}}


@pytest.fixture
def github(mocker: MockerFixture) -> FakeGitHub:
    fake = FakeGitHub()
    mocker.patch(_CLIENT, autospec=True, return_value=fake)
    return fake


def _receipt(capsys: pytest.CaptureFixture[str]) -> Json:
    return cast("Json", json.loads(capsys.readouterr().out))


@pytest.fixture
def feature_args(
    create_args: list[str], github: FakeGitHub, tmp_path: Path
) -> list[str]:
    del github
    (tmp_path / "body.md").write_text(
        "criteria:\n- Reports reach readers\n- Readers can check delivery times\n"
        "verification:\n- Check the delivery timestamp\n",
        encoding="utf-8",
    )
    return [*create_args[:-1], "--type", "Feature", "--parent", f"{_REPO}#2645"]


@pytest.mark.parametrize(
    "case",
    [
        (_REPO, False),
        (_REPO, True),
        ("tbhb-dev/work-private", False),
        ("tbhb-dev/work-private", True),
    ],
)
def test_create_preserves_template_and_reads_back_org_fields(
    create_args: list[str],
    github: FakeGitHub,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, bool],
) -> None:
    repository, explicit_fields = case
    github.repo = repository
    body = (
        "# Send reports to readers\n\n"
        "## Outcome\n\nReaders get reports on time.\n\n"
        "## Verification\n\n- V1: Check the delivery timestamp.\n"
    )
    (tmp_path / "body.md").write_text(body, encoding="utf-8")
    args = [*create_args[:-3], "--repo", repository]
    expected = {"Readiness": "Draft", "Priority": "Low"}
    status = "Todo" if explicit_fields else "Backlog"
    if explicit_fields:
        args += [
            "--status",
            "Todo",
            "--field",
            "Priority=High",
            "--field",
            "Readiness=Ready",
        ]
        expected = {"Priority": "High", "Readiness": "Ready"}
    assert issue_creation.main(args, _PROG) == 0
    assert capsys.readouterr().out == f"https://github.com/{repository}/issues/7\n7\n"
    stored = github.rest("GET", f"/repos/{repository}/issues/7")
    assert cast("str", stored["body"]).partition("\n\n<!--")[0] == body
    assert github.work_status == github.issue_status == status
    ref = IssueRef("tbhb-dev", repository.split("/")[1], 7)
    values = {
        key: field.value
        for key, field in issue_creation.org_fields.read_org_fields(
            ref, client=github
        ).items()
    }
    assert UUID(cast("str", values.pop("ID"))).version == 7
    assert values == expected


def test_create_sets_the_id_and_files_the_issue_under_work(
    create_args: list[str],
    github: FakeGitHub,
    tmp_path: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "body.md").write_text("verification:\n- Reports reach readers\n")
    link_parent = mocker.patch("tbhbdev.content.issues.link_sub_issue", autospec=True)
    link_blocker = mocker.patch("tbhbdev.content.issues.link_dependency", autospec=True)
    args = [a.replace("Chore", "Task") for a in create_args]
    args += ["--parent", "#3", "--blocked-by", "example/demo#5"]
    args += ["--field", "Priority=High", "--status", "Parked"]
    assert issue_creation.main(args, _PROG) == 0
    receipt = _receipt(capsys)
    assert receipt["status"] == "completed"
    assert receipt["id"] == receipt["request_id"] == _REQUEST
    assert receipt["issue_id"] == f"{_REPO}#7"
    assert receipt["pending_steps"] == []
    assert " ".join(cast("list[str]", receipt["completed_steps"])) == (
        "create_issue add_to_work verify_issue link_parent set_fields read_back "
        "link_blocker"
    )
    assert github.values == {"ID": _REQUEST, "Priority": "High", "Readiness": "Parked"}
    issue = IssueRef("tbhb-dev", "tbhbdev", 7)
    caller = "tbhbdev issue create"
    link_parent.assert_called_once_with(
        IssueRef("tbhb-dev", "tbhbdev", 3), issue, client=github, caller=caller
    )
    link_blocker.assert_called_once_with(
        issue, IssueRef("example", "demo", 5), client=github, caller=caller
    )


def test_create_links_every_repeated_blocker(
    create_args: list[str],
    github: FakeGitHub,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    link_blocker = mocker.patch("tbhbdev.content.issues.link_dependency", autospec=True)
    args = [*create_args, "--blocked-by", "example/demo#5", "--blocked-by", "#6"]
    assert issue_creation.main(args, _PROG) == 0
    receipt = _receipt(capsys)
    assert receipt["pending_steps"] == []
    assert cast("list[str]", receipt["completed_steps"]).count("link_blocker") == 1
    issue = IssueRef("tbhb-dev", "tbhbdev", 7)
    caller = "tbhbdev issue create"
    assert link_blocker.call_args_list == [
        mocker.call(issue, blocker, client=github, caller=caller)
        for blocker in (
            IssueRef("example", "demo", 5),
            IssueRef("tbhb-dev", "tbhbdev", 6),
        )
    ]


def test_create_reserves_a_version_7_id_by_default(
    create_args: list[str], github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    assert issue_creation.main([*create_args[:-3], "--json"], _PROG) == 0
    receipt = _receipt(capsys)
    assert UUID(cast("str", receipt["id"])).version == 7
    assert github.values["ID"] == receipt["id"]
    assert github.values["Readiness"] == "Draft"


def test_feature_create_links_the_parent_and_sets_fields_without_work_status(
    feature_args: list[str], github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    result = issue_creation.main([*feature_args, "--status", "Todo", "--json"], _PROG)
    output = capsys.readouterr()
    assert result == 0, output.err

    receipt = json.loads(output.out)
    assert receipt["status"] == "completed"
    assert receipt["pending_steps"] == []
    assert github.issue["parent_issue_url"] == (
        f"https://api.github.com/repos/{_REPO}/issues/2645"
    )
    assert github.work_status == "Todo"
    assert github.values == {"ID": _REQUEST, "Readiness": "Ready", "Priority": "Low"}


def test_create_prints_the_issue_and_records_the_caller_reason(
    create_args: list[str],
    github: FakeGitHub,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    reason = "Track report delivery"
    assert issue_creation.main([*create_args[:-1], "--reason", reason], _PROG) == 0
    captured = capsys.readouterr()
    assert captured.out == f"https://github.com/{_REPO}/issues/7\n7\n"
    assert captured.err == ""
    assert github.values["ID"] == _REQUEST
    entries = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    callers = [
        entry["caller"]
        for entry in map(json.loads, entries)
        if entry["verb"] == "create_issue"
    ]
    assert callers == [f"tbhbdev issue create: {reason}"]


def test_create_refuses_an_issue_with_a_mismatched_title(
    create_args: list[str], github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    github.issue_overrides["title"] = "Unexpected title"
    assert issue_creation.main(create_args, _PROG) == 1
    captured = capsys.readouterr()
    receipt = json.loads(captured.out)
    assert captured.err == "GitHub issue verification failed for title\n"
    assert receipt["status"] == "pending"
    assert receipt["issue_id"] == f"{_REPO}#7"
    assert receipt["completed_steps"] == ["create_issue", "add_to_work"]
    assert receipt["pending_steps"] == ["verify_issue", "set_fields", "read_back"]
    assert not github.values


@pytest.mark.parametrize(
    "case",
    [
        ("type", {"name": "Feature"}, "type"),
        ("labels", None, "labels"),
        ("labels", ["reports", "delivery"], "labels"),
        ("labels", [{"name": "reports"}], "labels"),
        ("body", None, "UUID"),
        ("body", "Missing the issue ID marker", "UUID"),
        (
            "body",
            (
                "criteria:\n- Reports reach readers\n\n\n"
                f"<!-- tbhbdev-issue-id:{_REQUEST} -->\n\nExtra text."
            ),
            "body",
        ),
    ],
)
def test_create_stays_pending_when_issue_verification_fails(
    create_args: list[str],
    github: FakeGitHub,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, object, str],
) -> None:
    field, value, mismatch = case
    github.issue_overrides[field] = value
    assert issue_creation.main(create_args, _PROG) == 1
    captured = capsys.readouterr()
    receipt = json.loads(captured.out)
    assert receipt["issue_id"] == f"{_REPO}#7"
    assert receipt["status"] == "pending"
    assert receipt["completed_steps"] == ["create_issue", "add_to_work"]
    assert receipt["pending_steps"] == ["verify_issue", "set_fields", "read_back"]
    assert f"GitHub issue verification failed for {mismatch}" in captured.err
    assert github.values == {}


def test_create_passes_the_explicit_reason_to_the_caller(
    create_args: list[str], github: FakeGitHub, mocker: MockerFixture
) -> None:
    set_fields = mocker.spy(issue_creation.org_fields, "set_org_fields")
    assert (
        issue_creation.main([*create_args, "--reason", "Restore delivery"], _PROG) == 0
    )
    set_fields.assert_any_call(
        IssueRef("tbhb-dev", "tbhbdev", 7),
        {"ID": _REQUEST, "Readiness": "Draft", "Priority": "Low"},
        client=github,
        caller="tbhbdev issue create: Restore delivery",
    )


def test_create_prints_the_issue_url_and_number_without_json(
    create_args: list[str], github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    assert issue_creation.main(create_args[:-1], _PROG) == 0
    captured = capsys.readouterr()
    assert captured.out == f"https://github.com/{_REPO}/issues/7\n7\n"
    assert captured.err == ""
    assert github.values["ID"] == _REQUEST
    assert github.work_status == "Backlog"


def test_create_refuses_a_markdown_body_with_an_empty_title(
    github: FakeGitHub, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    body = tmp_path / "body.md"
    body.write_text("# \n", encoding="utf-8")
    args = [f"--repo={_REPO}", "--type=Chore", "--title=Report", f"--body-file={body}"]
    assert issue_creation.main(args, _PROG) == 1
    assert (
        "Markdown must start with a nonempty level-one ATX heading"
        in capsys.readouterr().err
    )
    assert github.calls == []


@pytest.mark.parametrize(
    "case",
    [("stale_id", "other", "ID"), ("item_project", "PVT_other", "Work project item")],
)
def test_create_stays_pending_when_the_read_back_differs(
    create_args: list[str],
    github: FakeGitHub,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, str],
) -> None:
    attribute, value, mismatch = case
    setattr(github, attribute, value)
    assert issue_creation.main(create_args, _PROG) == 1
    captured = capsys.readouterr()
    receipt = json.loads(captured.out)
    assert receipt["status"] == "pending"
    assert receipt["pending_steps"] == ["read_back"]
    assert f"read-back failed for {mismatch}" in captured.err


def test_resumed_create_finishes_the_pending_steps(
    feature_args: list[str], github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    args = [*feature_args, "--json"]
    github.fail_set = True
    assert issue_creation.main(args, _PROG) == 1
    first = _receipt(capsys)
    assert first["completed_steps"] == [
        "create_issue",
        "add_to_work",
        "verify_issue",
        "link_parent",
    ]
    assert first["pending_steps"] == ["set_fields", "read_back"]

    assert issue_creation.main(args, _PROG) == 0
    second = _receipt(capsys)
    assert (second["status"], second["pending_steps"]) == ("completed", [])
    assert github.calls.count("POST /issues") == 1
    assert github.calls.count("add item") == 1
    assert github.calls.count("POST /issues/2645/sub_issues") == 1
    assert github.values["ID"] == _REQUEST


def test_resumed_create_keeps_a_later_status(
    create_args: list[str], github: FakeGitHub
) -> None:
    github.stale_id = "other"
    assert issue_creation.main(create_args, _PROG) == 1
    github.issue_status = github.work_status = "In progress"
    github.values["Readiness"] = "Ready"
    github.stale_id = None
    assert issue_creation.main(create_args, _PROG) == 0
    assert github.issue_status == "In progress"
    assert github.values["Readiness"] == "Ready"


def _record_link_keys(keys: list[str]) -> Callable[..., None]:
    def record(*_args: object, **_kwargs: object) -> None:
        active = issue_journal.current_request.get()
        assert active is not None
        keys.append(active.request_id)

    return record


def test_resumed_create_finishes_a_link_journaled_under_the_old_key(
    feature_args: list[str],
    mocker: MockerFixture,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    parent = IssueRef("tbhb-dev", "tbhbdev", 2645)
    journal = issue_journal.IssueJournal(root=tmp_path / "journal")
    with journal.request(f"{_REQUEST}:parent"):
        journal.reserve(
            "digest", ("resolve_endpoint", "link_sub_issue"), parent.issue_id
        )
    keys: list[str] = []
    mocker.patch(
        "tbhbdev.content.issues.link_sub_issue",
        autospec=True,
        side_effect=_record_link_keys(keys),
    )
    assert issue_creation.main([*feature_args, "--json"], _PROG) == 0
    assert _receipt(capsys)["pending_steps"] == []
    assert keys == [f"{_REQUEST}:parent"]


@pytest.mark.usefixtures("github")
def test_resumed_create_binds_the_old_blocker_key_to_the_last_blocker(
    create_args: list[str],
    mocker: MockerFixture,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    journal = issue_journal.IssueJournal(root=tmp_path / "journal")
    steps = ("resolve_endpoint", "link_dependency")
    with journal.request(f"{_REQUEST}:blocker"):
        journal.reserve("digest", steps, f"{_REPO}#7")
    keys: list[str] = []

    def write(*_args: object, **_kwargs: object) -> None:
        # Reserve like the real writer: a pending receipt rejects other requests.
        active = issue_journal.current_request.get()
        assert active is not None
        keys.append(active.request_id)
        digest = "digest" if active.request_id.endswith(":blocker") else "other"
        receipt = journal.reserve(digest, steps, f"{_REPO}#7")
        for step in steps:
            receipt = journal.advance(receipt, step, f"{_REPO}#7")

    mocker.patch(
        "tbhbdev.content.issues.link_dependency", autospec=True, side_effect=write
    )
    args = [*create_args, "--blocked-by", "example/demo#5", "--blocked-by", "#6"]
    assert issue_creation.main([*args, "--json"], _PROG) == 0
    assert _receipt(capsys)["pending_steps"] == []
    assert keys == [f"{_REQUEST}:blocker", f"{_REQUEST}:blocker:example/demo#5"]


def test_resumed_create_finishes_a_pending_old_blocker_before_the_status(
    create_args: list[str],
    github: FakeGitHub,
    mocker: MockerFixture,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    github.fail_set = True
    assert issue_creation.main(create_args, _PROG) == 1
    capsys.readouterr()
    journal = issue_journal.IssueJournal(root=tmp_path / "journal")
    steps = ("resolve_endpoint", "link_dependency")
    with journal.request(f"{_REQUEST}:blocker"):
        old = journal.reserve("digest", steps, f"{_REPO}#7")

    def write(*_args: object, **_kwargs: object) -> None:
        receipt = old
        for step in steps:
            receipt = journal.advance(receipt, step, f"{_REPO}#7")

    mocker.patch(
        "tbhbdev.content.issues.link_dependency", autospec=True, side_effect=write
    )
    args = [*create_args, "--blocked-by", "example/demo#5", "--json"]
    assert issue_creation.main(args, _PROG) == 0
    assert _receipt(capsys)["pending_steps"] == []
    assert github.issue_status == "Backlog"


@pytest.mark.parametrize("flags", [["--dry-run"], ["--dry-run", "--json"]])
def test_create_dry_run_prints_the_planned_writes(
    feature_args: list[str],
    flags: list[str],
    github: FakeGitHub,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert issue_creation.main([*feature_args, *flags], _PROG) == 0
    output = json.loads(capsys.readouterr().out)
    preview = output["preview"] if "--json" in flags else output
    assert (preview["parent"], preview["org_fields"], preview["status"]) == (
        f"{_REPO}#2645",
        {"ID": _REQUEST, "Readiness": "Draft", "Priority": "Low"},
        "Backlog",
    )
    work = preview["work"]
    assert work["add_item"]["variables"]["project"] == "PVT_work"
    [status] = work["set_fields"]
    assert status["variables"]["value"] == {"singleSelectOptionId": "WORK_Backlog"}
    assert not any(call.startswith("POST ") for call in github.calls)
    assert not (tmp_path / "journal").exists()


@pytest.mark.parametrize("kind", ["Change", "Chore", "Plan"])
def test_create_dry_run_accepts_a_markdown_body_from_outside_the_repository(
    create_args: list[str],
    kind: str,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tmp_path = Path(create_args[create_args.index("--body-file") + 1]).parent
    text = "# Report\n\n## Outcome\n\nReaders get reports.\n\n- AC1: Reports send.\n"
    body = tmp_path / "markdown.md"
    body.write_text(text, encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    args = [*create_args[:-1], "--dry-run"]
    args[args.index("--body-file") + 1] = str(body)
    args[1] = f"--type={kind}"
    assert issue_creation.main(args, _PROG) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["type"] == kind
    assert payload["body"].startswith(text)
    assert "POST /issues" not in github.calls


def test_create_dry_run_accepts_a_markdown_body_with_frontmatter(
    create_args: list[str], github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    tmp_path = Path(create_args[create_args.index("--body-file") + 1]).parent
    text = (
        "---\nrelates_to: []\n---\n"
        "# Report\n\n## Outcome\n\nReaders get reports.\n\n- AC1: Reports send.\n"
    )
    body = tmp_path / "frontmatter.md"
    body.write_text(text, encoding="utf-8")
    args = [*create_args[:-1], "--dry-run"]
    args[args.index("--body-file") + 1] = str(body)
    args[1] = "--type=Chore"
    assert issue_creation.main(args, _PROG) == 0
    assert json.loads(capsys.readouterr().out)["body"].startswith(text)
    assert "POST /issues" not in github.calls


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("---\nrelates_to: []\n# Report\n", "unterminated frontmatter"),
        ("---\n- one\n---\n# Report\n", "must be a mapping"),
    ],
)
def test_create_refuses_invalid_frontmatter(
    create_args: list[str],
    github: FakeGitHub,
    capsys: pytest.CaptureFixture[str],
    text: str,
    message: str,
) -> None:
    body = Path(create_args[create_args.index("--body-file") + 1])
    body.write_text(text, encoding="utf-8")
    args = [create_args[0], "--type=Chore", *create_args[2:-1], "--dry-run"]
    assert issue_creation.main(args, _PROG) == 1
    assert message in capsys.readouterr().err
    assert github.calls == []


def test_create_dry_run_omits_an_unspecified_parent(
    create_args: list[str], github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    assert issue_creation.main([*create_args, "--dry-run"], _PROG) == 0
    preview = _receipt(capsys)["preview"]
    assert "parent" not in cast("Json", preview)
    assert "POST /issues" not in github.calls


@pytest.mark.parametrize(
    ("setting", "message"),
    [("work_title", "no Work project"), ("work_options", "no Status option")],
)
def test_create_refuses_missing_work_configuration(
    create_args: list[str],
    github: FakeGitHub,
    capsys: pytest.CaptureFixture[str],
    setting: str,
    message: str,
) -> None:
    setattr(github, setting, "Other" if setting == "work_title" else ["Other"])
    assert issue_creation.main(create_args, _PROG) == 1
    assert message in capsys.readouterr().err
    assert "POST /issues" not in github.calls


@pytest.mark.parametrize(
    ("flags", "message"),
    [
        (["--repo", "example/demo", "--status", "Parked"], "require --repo"),
        (["--field", "Priority"], "expected NAME=VALUE"),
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


def test_create_dry_run_checks_a_markdown_plan_draft(
    create_args: list[str],
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = Path(create_args[create_args.index("--body-file") + 1])
    monkeypatch.chdir(body.parent.parent)
    body.write_text("# Sequence the rollout\n", encoding="utf-8")
    lint = cast("MockType", issue_creation.close.vet.lint)
    args = [*create_args[:-1], "--dry-run"]
    args[1] = "--type=Plan"
    assert issue_creation.main(args, _PROG) == 0
    lint.assert_called_once_with("# Sequence the rollout\n", "plan")
    assert "POST /issues" not in github.calls


def test_plan_create_check_read_and_replay_while_refresh_is_idle(
    create_args: list[str],
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    args, store = issue_fixtures.prepare_plan(create_args, monkeypatch, _REPO)
    assert issue.main(["create", *args, "--label=area:reports"], "tbhbdev") == 0
    ref = f"{_REPO}#7"
    assert _receipt(capsys)["issue_id"] == ref
    mocker.patch.object(issue_check, "GitHubClient", autospec=True, return_value=github)
    assert issue.main(["check", ref, "--json"], "tbhbdev") == 0
    assert _receipt(capsys)["outcome"] == "pass"

    issue_fixtures.stub_issue_reads(mocker, github.issue, github.values["ID"])
    list_args = ["list", "--repo", _REPO, "--type", "Plan", "--json"]
    assert issue.main(list_args, "tbhbdev") == 0
    assert [
        row["address"] for row in cast("list[Json]", _receipt(capsys)["issues"])
    ] == [ref]
    assert issue.main(["view", ref, "--json"], "tbhbdev") == 0
    assert cast("Json", _receipt(capsys)["issue"])["type"] == "Plan"

    fetch = issue_fixtures.replay_plan_deliveries(mocker, github.issue, _REPO)
    for _ in range(2):
        assert issue.main(["refresh", "--repo", _REPO], "tbhbdev") == 0
        assert _receipt(capsys) == {"cursor": 3}
    fetch.assert_not_called()
    assert store.list_rows("issue") == []


@pytest.mark.usefixtures("create_args")
def test_markdown_draft_of_a_type_without_a_schema_is_not_linted(
    capsys: pytest.CaptureFixture[str],
) -> None:
    lint = cast("MockType", issue_creation.close.vet.lint)
    args = argparse.Namespace(type="Request", parent=None, title="Pick a queue")
    issue_creation.close.validate_issue(args, "# Pick a queue\n")
    assert capsys.readouterr().err == "no schema check for type Request\n"
    lint.assert_not_called()


def test_create_dry_run_lints_a_markdown_decision(
    create_args: list[str],
    github: FakeGitHub,
    capsys: pytest.CaptureFixture[str],
) -> None:
    body = Path(create_args[create_args.index("--body-file") + 1])
    text = "# Keep report delivery simple\n"
    body.write_text(text, encoding="utf-8")
    args = [*create_args[:-3], "--dry-run"]
    github.repo = "example/demo"
    args[0] = f"--repo={github.repo}"
    args[1] = "--type=Decision"

    assert issue_creation.main(args, _PROG) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    preview = json.loads(captured.out)
    assert preview["type"] == "Decision"
    assert preview["body"].startswith(text)
    cast("MockType", issue_creation.close.vet.lint).assert_called_once_with(
        text, "decision"
    )
    assert "POST /issues" not in github.calls


def test_create_dry_run_lints_a_markdown_decision_in_a_private_repository(
    create_args: list[str],
    github: FakeGitHub,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    github.repo = "tbhb-dev/work-private"
    github.visibility = "private"
    (tmp_path / "body.md").write_text("# Keep weekly reports\n", encoding="utf-8")
    lint = cast("MockType", issue_creation.close.vet.lint)
    args = [*create_args[2:-3], f"--repo={github.repo}", "--type=Decision", "--dry-run"]

    assert issue_creation.main(args, _PROG) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out)["type"] == "Decision"
    lint.assert_called_once_with("# Keep weekly reports\n", "decision")
    assert github.calls == ["GET "]
    assert not (tmp_path / "journal").exists()


def test_create_change_validates_prose_with_vet(
    create_args: list[str],
    github: FakeGitHub,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    lint = cast("MockType", issue_creation.close.vet.lint)
    prose = (
        "## Change\n\nInstall the new certificate and reload the proxy service.\n\n"
        "## Rollback\n\nRestore the previous certificate and reload the proxy.\n\n"
        "## Approver\n\nThe operations lead approved this rotation.\n"
    )
    body = tmp_path / "body.md"
    body.write_text(prose, encoding="utf-8")
    args = [arg.replace("Chore", "Change") for arg in create_args]
    assert issue_creation.main([*args, "--dry-run"], _PROG) == 0
    preview = cast("Json", _receipt(capsys)["preview"])
    assert preview["type"] == "Change"
    assert cast("str", preview["body"]).partition("\n\n<!--")[0] == prose
    lint.assert_called_once_with(f"# Send reports to readers\n\n{prose}", "change")

    lint.return_value = issue_creation.close.vet.CheckResult(
        (
            issue_creation.close.vet.Finding(
                "cue", "blocks.approver", "field is required but not present"
            ),
        )
    )
    body.write_text("Plain text without headings.\n", encoding="utf-8")
    assert issue_creation.main([*args, "--dry-run"], _PROG) == 1
    assert "blocks.approver" in capsys.readouterr().err
    assert not any(call.startswith("POST ") for call in github.calls)


def test_private_repository_create_files_the_issue_and_reads_work_status_back(
    create_args: list[str], github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    github.repo = "tbhb-dev/work-private"
    github.visibility = "private"
    args = [*create_args[:-3], "--repo", github.repo, "--status", "Todo", "--json"]
    assert issue_creation.main(args, _PROG) == 0
    receipt = _receipt(capsys)
    assert receipt["status"] == "completed"
    assert receipt["issue_id"] == "tbhb-dev/work-private#7"
    assert github.calls[0] == "GET "
    assert github.work_status == github.issue_status == "Todo"
    assert github.values.pop("ID") == receipt["request_id"]
    assert github.values == {"Readiness": "Ready", "Priority": "Low"}
    assert github.apps == ["issues"]


@pytest.mark.parametrize(
    "case",
    [
        ("Chore", "issues", "--json"),
        ("Decision", "requests", ""),
        ("Decision", "requests", "--json"),
        ("Problem", "issues", ""),
        ("Problem", "issues", "--json"),
    ],
)
def test_private_repository_routes_each_type_to_its_app(
    create_args: list[str],
    github: FakeGitHub,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, str],
) -> None:
    issue_type, app, flag = case
    github.repo = "tbhb-dev/work-private"
    github.visibility = "private"
    args = [a.replace("Chore", issue_type) for a in create_args[:-3]]
    args += ["--repo", github.repo, *([flag] if flag else [])]
    code = issue_creation.main(args, _PROG)
    captured = capsys.readouterr()
    if flag == "--json" and issue_type != "Chore":
        assert code == 1
        assert f"{issue_type} issues use a separate app" in captured.err
        assert github.calls == []
        return
    assert github.calls[0] == "GET "
    assert (code, github.apps) == (0, [app])
    assert "POST /issues" in github.calls
    assert github.work_status == ("Backlog" if issue_type == "Chore" else None)


def test_create_names_the_error_when_github_is_unreachable_and_writes_nothing(
    create_args: list[str], github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    github.repo = "tbhb-dev/work-private"
    github.visibility = "private"
    github.unreachable = True
    args = [*create_args[:-3], "--repo", github.repo, "--json"]
    assert issue_creation.main(args, _PROG) == 1
    captured = capsys.readouterr()
    assert "GitHub is unreachable" in captured.err
    assert "error connecting to api.github.com" in captured.err
    assert github.calls == ["GET "]
    assert github.work_status is None
    assert json.loads(captured.out)["status"] == "pending"
