# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for `tbhbdev issue create` on the public repository."""

import json
from typing import cast
from uuid import UUID
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.pull_request import issue_creation
lazy from tbhbdev.content.issue_client import IssueRef
lazy from tbhbdev.support.json import Json

_REPO = "tbhb-dev/tbhbdev"
_BASE = f"/repos/{_REPO}"
_REQUEST = "12345678-1234-4234-8234-123456789abc"
_CLIENT = "tbhbdev.pull_request.issue_creation.GitHubClient"
_PROG = "tbhbdev issue"
_FIELDS: dict[str, tuple[str, str, list[str]]] = {
    "ID": ("F_ID", "TEXT", []),
    "Readiness": ("F_READY", "SINGLE_SELECT", ["Draft", "Needs info", "Parked"]),
    "Work status": ("F_WORK", "SINGLE_SELECT", ["Backlog", "Todo"]),
    "Priority": ("F_PRIO", "SINGLE_SELECT", ["High", "Low"]),
}


class FakeGitHub:
    """Answer the REST and GraphQL calls of an issue create in memory."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.issue: Json = {}
        self.values: dict[str, str] = {}
        self.work_status: str | None = None
        self.fail_set = False
        self.stale_id: str | None = None
        self.stale_status: str | None = None

    def configure(self, *_args: object, **_kwargs: object) -> None:
        """Accept the repository and Projects access like the real client."""

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        self.calls.append(f"{method} {path.removeprefix(_BASE)}")
        if path == _BASE:
            return {"full_name": _REPO, "visibility": "public"}
        if path.endswith("/issues/3"):
            return {"type": {"name": "Feature"}}
        if method == "POST":
            assert payload is not None
            self.issue = {
                **payload,
                "number": 7,
                "node_id": "I_7",
                "type": {"name": payload["type"]},
                "labels": [
                    {"name": name} for name in cast("list[str]", payload["labels"])
                ],
            }
            return {"number": 7}
        return self.issue

    def graphql(self, query: str, variables: Json) -> Json:
        handlers = {
            "setIssueFieldValue": self._set_fields,
            "issueFieldValues": self._read_fields,
            "issueFields(": self._declared,
            "projectsV2": self._work_project,
            "addProjectV2ItemById": self._add_item,
            "updateProjectV2ItemFieldValue": self._set_status,
            "fieldValueByName": self._read_status,
        }
        return next(h for marker, h in handlers.items() if marker in query)(variables)

    def _read_status(self, _variables: Json) -> Json:
        item = {
            "project": {"id": "PVT_work"},
            "fieldValueByName": {"name": self.stale_status or self.work_status},
        }
        return {"data": {"node": {"projectItems": {"nodes": [item]}}}}

    def _add_item(self, _variables: Json) -> Json:
        self.calls.append("add item")
        return {"data": {"addProjectV2ItemById": {"item": {"id": "ITEM"}}}}

    def _set_status(self, variables: Json) -> Json:
        if variables["value"] == {"singleSelectOptionId": "O_BACKLOG"}:
            self.work_status = "Backlog"
        return {}

    def _set_fields(self, variables: Json) -> Json:
        if self.fail_set:
            self.fail_set = False
            message = "GitHub is unavailable"
            raise RuntimeError(message)
        names = {spec[0]: name for name, spec in _FIELDS.items()}
        for sent in cast("list[Json]", variables["fields"]):
            name = names[cast("str", sent["fieldId"])]
            value = sent.get("textValue") or sent.get("singleSelectOptionId")
            self.values[name] = cast("str", value).removeprefix("O_")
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

    @staticmethod
    def _declared(_variables: Json) -> Json:
        nodes = [
            {"id": id_, "name": name, "dataType": kind, "visibility": "ALL"}
            | {"options": [{"id": f"O_{o}", "name": o} for o in options]}
            for name, (id_, kind, options) in _FIELDS.items()
        ]
        return {"data": {"organization": {"issueFields": {"nodes": nodes}}}}

    @staticmethod
    def _work_project(_variables: Json) -> Json:
        backlog = {"id": "O_BACKLOG", "name": "Backlog"}
        status = {"id": "F_STATUS", "name": "Status", "options": [backlog]}
        project = {"id": "PVT_work", "title": "Work", "fields": {"nodes": [status]}}
        return {"data": {"organization": {"projectsV2": {"nodes": [project]}}}}


@pytest.fixture
def github(mocker: MockerFixture) -> FakeGitHub:
    fake = FakeGitHub()
    mocker.patch(_CLIENT, autospec=True, return_value=fake)
    return fake


def _no_scan(*_args: object) -> None:
    """Skip the secret scan, which needs the repository tools."""


@pytest.fixture
def create_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> list[str]:
    monkeypatch.delenv("TBHBDEV_RUN_LOG", raising=False)
    monkeypatch.delenv("TBHBDEV_RUN_STAMP_DIR", raising=False)
    body = tmp_path / "body.md"
    body.write_text("criteria:\n- Reports reach readers\n", encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "github")
    mocker.patch("tbhbdev.content.issues._scan", autospec=True, side_effect=_no_scan)
    return [
        f"--repo={_REPO}",
        "--type=Chore",
        "--title=Send reports to readers",
        "--body-file",
        str(body),
        "--label=reports",
        "--label=delivery",
        "--request-id",
        _REQUEST,
        "--json",
    ]


def _receipt(capsys: pytest.CaptureFixture[str]) -> Json:
    return cast("Json", json.loads(capsys.readouterr().out))


def test_create_sets_the_id_and_files_the_issue_under_work(
    create_args: list[str],
    github: FakeGitHub,
    tmp_path: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "body.md").write_text("verification:\n- Reports reach readers\n")
    links: list[tuple[str, tuple[str, ...]]] = []

    def record(kind: str) -> Callable[..., None]:
        def write(*refs: IssueRef, **_kwargs: object) -> None:
            links.append((kind, tuple(ref.issue_id for ref in refs)))

        return write

    for name, kind in (("link_sub_issue", "parent"), ("link_dependency", "blocker")):
        mocker.patch(
            f"tbhbdev.content.issues.{name}", autospec=True, side_effect=record(kind)
        )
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
        "create_issue add_to_work verify_issue set_fields read_back "
        "link_parent link_blocker"
    )
    assert github.values == {
        "ID": _REQUEST,
        "Priority": "High",
        "Readiness": "Parked",
        "Work status": "Backlog",
    }
    assert links == [
        ("parent", (f"{_REPO}#3", f"{_REPO}#7")),
        ("blocker", (f"{_REPO}#7", "example/demo#5")),
    ]


def test_create_reserves_a_version_7_id_by_default(
    create_args: list[str], github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    assert issue_creation.main([*create_args[:-3], "--json"], _PROG) == 0
    receipt = _receipt(capsys)
    assert UUID(cast("str", receipt["id"])).version == 7
    assert github.values["ID"] == receipt["id"]
    assert github.values["Readiness"] == "Draft"


@pytest.mark.parametrize(
    "case",
    [("id", "other", "ID"), ("status", "Done", "Status")],
)
def test_create_stays_pending_when_the_read_back_differs(
    create_args: list[str],
    github: FakeGitHub,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, str],
) -> None:
    stale, value, mismatch = case
    setattr(github, f"stale_{stale}", value)
    assert issue_creation.main(create_args, _PROG) == 1
    captured = capsys.readouterr()
    receipt = json.loads(captured.out)
    assert receipt["status"] == "pending"
    assert receipt["pending_steps"] == ["read_back"]
    assert f"read-back failed for {mismatch}" in captured.err


def test_resumed_create_finishes_the_pending_steps(
    create_args: list[str], github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    github.fail_set = True
    assert issue_creation.main(create_args, _PROG) == 1
    first = _receipt(capsys)
    assert first["completed_steps"] == ["create_issue", "add_to_work", "verify_issue"]
    assert first["pending_steps"] == ["set_fields", "read_back"]

    assert issue_creation.main(create_args, _PROG) == 0
    second = _receipt(capsys)
    assert (second["status"], second["pending_steps"]) == ("completed", [])
    assert github.calls.count("POST /issues") == 1
    assert github.calls.count("add item") == 1
    assert github.values["ID"] == _REQUEST


@pytest.mark.parametrize("flags", [[], ["--json"]])
def test_create_dry_run_prints_the_planned_writes(
    create_args: list[str],
    flags: list[str],
    github: FakeGitHub,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = [a for a in create_args if a != "--json"]
    assert issue_creation.main([*args, "--dry-run", *flags], _PROG) == 0
    output = json.loads(capsys.readouterr().out)
    preview = output["preview"] if flags else output
    assert (preview["org_fields"], preview["status"]) == ({"ID": _REQUEST}, "Draft")
    work = preview["work"]
    assert work["add_item"]["variables"]["project"] == "PVT_work"
    [status] = work["set_fields"]
    assert status["variables"]["value"] == {"singleSelectOptionId": "O_BACKLOG"}
    assert "POST /issues" not in github.calls
    assert not (tmp_path / "journal").exists()


@pytest.mark.usefixtures("github")
def test_create_status_and_field_need_the_public_repository(
    create_args: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    args = [*create_args, "--repo", "example/demo", "--status", "Parked"]
    with pytest.raises(SystemExit, match=r"^2$"):
        issue_creation.main(args, _PROG)
    assert "require --repo" in capsys.readouterr().err
