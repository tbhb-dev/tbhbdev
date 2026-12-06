import json
import shlex
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from tbhbdev import cli
from tbhbdev.content_vet import CheckResult, Finding

if TYPE_CHECKING:
    from pathlib import Path

ISSUE = "/repos/example/demo/issues/7"
COMMENT = ["issue", "comment", "example/demo#7", "--body", "Read the report."]
VIEWER = {"data": {"viewer": {"login": "build-duty[bot]"}}}
REPO = {"full_name": "example/demo", "visibility": "public"}


def test_work_notes_recover_a_lost_reply_and_keep_attribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    posted: list[dict[str, object]] = []
    scan = Mock()

    def rest(
        method: str, path: str, payload: dict[str, object] | None = None
    ) -> object:
        if path == f"{ISSUE}/comments?per_page=100&page=1":
            return [{"body": "An unrelated comment"}] * 100
        if path == f"{ISSUE}/comments?per_page=100&page=2":
            return posted
        if path == "/repos/example/demo/issues/comments/101":
            return {"issue_url": f"https://api.github.com{ISSUE}"}
        if path == "/repos/example/demo":
            return REPO
        assert (method, path) == ("POST", f"{ISSUE}/comments")
        assert payload is not None
        assert payload["body"] == scan.call_args.args[0]
        posted.append({"id": 101 + len(posted), **payload})
        if len(posted) == 1:
            message = "response lost after append"
            raise OSError(message)
        return posted[-1]

    audit = tmp_path / "audit.jsonl"
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(audit))
    api = SimpleNamespace(rest=rest, graphql=Mock(return_value=VIEWER))
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", Mock(return_value=api))
    monkeypatch.setattr("tbhbdev.content.issues._scan", scan)
    vet = Mock(return_value=CheckResult())
    monkeypatch.setattr("tbhbdev.content.issues.check", vet)

    command = ["issue", "comment", "example/demo#7", "--request-id"]
    evidence = shlex.split("verify-7 --kind evidence --body 'Read the `report`.'")
    assert cli.main([*command, *evidence]) == 2
    assert "response lost after append (request ID verify-7)" in capsys.readouterr().err
    for _ in range(2):
        assert cli.main([*command, *evidence]) == 0
        assert json.loads(capsys.readouterr().out) == {"id": posted[0]["id"]}
    assert len(posted) == 1
    body = str(posted[0]["body"])
    assert "Work note kind: evidence" in body
    assert "tbhbdev-note:" in body

    correction = shlex.split(
        """decide-7 --kind decision --corrects 101 --original-author Riley
        --original-time 2026-12-05T12:00:00Z --body 'Use corrected `report.json`.'"""
    )
    assert cli.main([*command, *correction]) == 0
    assert json.loads(capsys.readouterr().out) == {"id": 102}
    body = str(posted[1]["body"])
    assert "issues/7#issuecomment-101" in body
    assert "Original author: <code>Riley</code>" in body
    assert "Original time: <code>2026-12-05T12:00:00Z</code>" in body
    assert "Authenticated duty: `build-duty[bot]`" in body
    assert vet.call_args.kwargs["variant_schema"].name == "issue-comment.work-note.cue"
    entries = list(map(json.loads, audit.read_text(encoding="utf-8").splitlines()))
    assert [(entry["verb"], entry["scan"]) for entry in entries] == [
        ("add_comment", "pass")
    ] * 2


@pytest.fixture
def note_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    api = Mock()
    api.graphql.return_value = VIEWER
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", Mock(return_value=api))
    monkeypatch.setattr("tbhbdev.content.issues._scan", Mock())
    monkeypatch.setattr(
        "tbhbdev.content.issues.check", Mock(return_value=CheckResult())
    )
    return api


def test_local_comment_rejects_work_note_flags(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        cli.main(["issue", "comment", "7", "--body", "Note", "--kind", "update"]) == 64
    )
    assert "work notes require a live issue reference" in capsys.readouterr().err


def test_dry_run_previews_a_scanned_note_without_writing(
    note_client: Mock, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    note_client.rest.return_value = REPO
    assert cli.main([*COMMENT, "--dry-run"]) == 0
    preview = json.loads(capsys.readouterr().out)["body"]
    assert "Work note kind: update" in preview
    assert "Read the report." in preview
    note_client.rest.assert_called_once_with("GET", "/repos/example/demo")
    assert not (tmp_path / "journal").exists()


def test_invalid_note_refused_before_contacting_github(
    note_client: Mock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    refusal = Finding("work-note", "", "Invalid work note")
    monkeypatch.setattr(
        "tbhbdev.content.issues.check", Mock(return_value=CheckResult((refusal,)))
    )
    assert cli.main(COMMENT) == 1
    assert "Invalid work note" in capsys.readouterr().err
    note_client.graphql.assert_not_called()
    note_client.rest.assert_not_called()


def test_note_requires_an_authenticated_duty(
    note_client: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    note_client.graphql.return_value = {"data": {"viewer": {"login": "invalid login"}}}
    assert cli.main(COMMENT) == 1
    assert "cannot confirm the authenticated duty" in capsys.readouterr().err
    note_client.rest.assert_not_called()


def test_correction_refuses_a_comment_from_another_issue(
    note_client: Mock, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    note_client.rest.side_effect = [
        REPO,
        {"issue_url": f"https://api.github.com{ISSUE}1"},
    ]
    assert cli.main([*COMMENT, "--corrects", "101"]) == 1
    assert "the corrected comment must belong to this issue" in capsys.readouterr().err
    assert note_client.rest.call_count == 2
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize(
    ("comments", "message"),
    [
        ({}, "work note recovery could not read issue comments"),
        ([], "work note outcome is uncertain because its marker was not found"),
    ],
)
def test_unconfirmed_write_stays_pending(
    note_client: Mock,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    comments: object,
    message: str,
) -> None:
    note_client.rest.side_effect = [REPO, {"id": 0}, REPO, comments]
    argv = [*COMMENT, "--request-id", "unconfirmed"]
    assert cli.main(argv) == 2
    assert "GitHub returned no comment ID" in capsys.readouterr().err
    assert cli.main(argv) == 2
    assert message in capsys.readouterr().err
    assert [call.args[0] for call in note_client.rest.call_args_list] == [
        "GET",
        "POST",
        "GET",
        "GET",
    ]
    assert not (tmp_path / "audit.jsonl").exists()
