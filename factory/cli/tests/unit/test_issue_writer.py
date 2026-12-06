import fcntl
import json
from hashlib import sha256
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from tbhbdev import cli

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    "case",
    [
        ("unknown", "2", [], "TBHBDEV_ISSUE_WRITER must be vault or github"),
        ("github", "2", [], "GitHub writes require owner/repo#N"),
        ("github", "example/demo#2", ["--lock-held"], "accept no vault flags"),
        (None, "2", ["--if-sha", "hash"], "require TBHBDEV_ISSUE_WRITER=vault"),
        ("vault", "../outside", [], "the issue note must be inside the vault"),
    ],
)
def test_writer_rejects_invalid_routing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str | None, str, list[str], str],
) -> None:
    writer, issue_id, flags, error = case
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path / "vault"))
    if writer is None:
        monkeypatch.delenv("TBHBDEV_ISSUE_WRITER", raising=False)
    else:
        monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", writer)
    client = Mock()
    monkeypatch.setattr("tbhbdev.issue.GhClient", client)

    assert cli.main(["issue", "reopen", issue_id, *flags]) == 64
    assert error in capsys.readouterr().err
    client.assert_not_called()


def test_vault_writer_requires_frontmatter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "vault")
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path))
    note = tmp_path / "2.md"
    before = b"Issue text without frontmatter.\n"
    note.write_bytes(before)

    digest = sha256(before).hexdigest()
    assert cli.main(["issue", "reopen", "2", "--if-sha", digest]) == 1
    assert "the issue note needs YAML frontmatter" in capsys.readouterr().err
    assert note.read_bytes() == before


def test_vault_write_without_request_id_preserves_previous_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "vault")
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path))
    note = tmp_path / "2.md"
    before = b'---\nstate: closed\nlast_request_id: "prior"\n---\nIssue text.\n'
    note.write_bytes(before)

    digest = sha256(before).hexdigest()
    assert cli.main(["issue", "reopen", "2", "--if-sha", digest]) == 0
    assert note.read_bytes() == (
        b'---\nstate: open\nlast_request_id: "prior"\nversion: 1\n---\nIssue text.\n'
    )


def test_github_close_dry_run_validates_without_patching(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "github")
    client = Mock()
    client.rest.return_value = {"state": "open"}
    monkeypatch.setattr("tbhbdev.issue.GhClient", Mock(return_value=client))
    close_issue = Mock()
    monkeypatch.setattr("tbhbdev.issue.content.close_issue", close_issue)
    issue_id = "example/demo#2"

    command = ["issue", "update", issue_id, "--state", "closed", "--dry-run"]
    assert cli.main(command) == 0
    assert json.loads(capsys.readouterr().out) == {
        "dry_run": True,
        "issue": {"state": "closed"},
    }
    client.rest.assert_called_once_with("GET", "/repos/example/demo/issues/2")
    close_issue.assert_called_once()
    ref, reason = close_issue.call_args.args
    assert ref.path == "/repos/example/demo/issues/2"
    assert reason == "completed"
    assert close_issue.call_args.kwargs == {"client": client, "dry_run": True}


@pytest.mark.parametrize(
    ("verb", "flags", "expected"),
    [
        ("update", ["--title", "Renamed"], b'title: "Renamed"\r\nstate: closed'),
        ("comment", ["--body", "One comment"], b"One comment"),
        ("reopen", [], b"state: open\r\n"),
    ],
)
def test_writer_selects_one_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    verb: str,
    flags: list[str],
    expected: bytes,
) -> None:
    issue_id = "example/demo#2"
    note = tmp_path / f"{issue_id}.md"
    note.parent.mkdir()
    before = (
        b"---\r\ntitle: >-\r\n  Original\r\nstate: closed\r\n---\r\nIssue text.\r\n"
    )
    note.write_bytes(before)
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path))
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "vault")
    client = Mock()
    monkeypatch.setattr("tbhbdev.issue.GhClient", Mock(return_value=client))
    monkeypatch.setattr("tbhbdev.issue.audit", Mock())
    monkeypatch.setattr("tbhbdev.issue.visibility", Mock(return_value="PUBLIC"))
    monkeypatch.setattr("tbhbdev.issue.content.check_text", Mock())
    comment = Mock(return_value={"id": 7})
    monkeypatch.setattr("tbhbdev.issue.content.add_comment", comment)
    client.rest.return_value = {"state": "closed"}
    command = ["issue", verb, issue_id, *flags]

    flock = Mock(wraps=fcntl.flock)
    monkeypatch.setattr(fcntl, "flock", flock)
    assert cli.main(command) == 75
    stale = sha256(before.replace(b"\r\n", b"\n")).hexdigest()
    assert cli.main([*command, "--if-sha", stale]) == 75
    assert note.read_bytes() == before
    assert flock.call_count == 2
    client.rest.assert_not_called()
    comment.assert_not_called()

    digest = sha256(before).hexdigest()
    checked = [*command, "--if-sha", digest, "--request-id", "req-1"]
    assert cli.main([*checked, "--dry-run"]) == 0
    assert note.read_bytes() == before
    with (tmp_path / ".lock").open("a") as lock:
        flock(lock, fcntl.LOCK_EX)
        flock.reset_mock()
        flock.side_effect = AssertionError("caller already holds the lock")
        assert cli.main([*checked, "--lock-held"]) == 0
        flock.assert_not_called()
    after = note.read_bytes()
    assert after.count(expected) == 1
    assert b"version: 1\r\n" in after
    assert b'last_request_id: "req-1"\r\n' in after

    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "github")
    assert cli.main(command) == 0
    assert note.read_bytes() == after
    if verb == "comment":
        comment.assert_called_once()
    else:
        payload = {"title": "Renamed"} if verb == "update" else {"state": "open"}
        client.rest.assert_any_call("PATCH", "/repos/example/demo/issues/2", payload)
