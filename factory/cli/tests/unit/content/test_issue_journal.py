import os
import shutil
from functools import partial
from typing import override
from unittest.mock import patch
lazy from pathlib import Path

import pytest
from unit.content.test_issues import REF, RecordingClient
from unit.content.test_issues import scans as issue_scans

from tbhbdev.content import issues as cw

scans = issue_scans
create_issue = partial(cw.create_issue, "example/demo", "T", "B", issue_type="Task")


class FailField(RecordingClient):
    @override
    def graphql(self, query: str, variables: cw.Json) -> cw.Json:
        if variables.get("field") == "F2":
            message = "boom"
            raise RuntimeError(message)
        return super().graphql(query, variables)


def test_journal_origin_and_replay(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    journal, client = cw.IssueJournal(cache_dir=cache), RecordingClient()
    with journal.request("req-1", expected_revision=0, origin="vault:f1"):
        for _ in range(2):
            assert create_issue(client=client) == REF
    [(_, _, payload)] = client.calls
    assert "origin" not in (payload or {})
    assert not journal.root.is_relative_to(cache)
    assert journal.root.stat().st_mode & 0o777 == 0o700
    shutil.rmtree(cache)
    journal = cw.IssueJournal(cache_dir=cache)
    assert journal.origin_of(REF) == "vault:f1"
    receipt = journal.receipt("req-1")
    assert receipt is not None
    assert receipt.issue_id == REF.issue_id
    assert receipt.origin == "vault:f1"
    assert receipt.status == "completed"
    assert receipt.completed_steps == ("create_issue",)
    assert receipt.revisions["current"] == 1
    assert all((receipt.request_digest, receipt.opaque_marker))


def test_journal_resumes_only_pending_project_fields(tmp_path: Path) -> None:
    journal = cw.IssueJournal(root=tmp_path / "journal")
    create = partial(
        create_issue, project="P", fields={"F1": {"text": "1"}, "F2": {"text": "2"}}
    )

    failed = FailField()
    with (
        journal.request("rm", origin="v:o2"),
        pytest.raises(RuntimeError, match="boom"),
    ):
        create(client=failed)
    assert all("origin" not in (payload or {}) for _, _, payload in failed.calls)
    journal = cw.IssueJournal(root=journal.root)
    pending = journal.receipt("rm")
    assert pending is not None
    assert (pending.status, pending.completed_steps, pending.pending_steps) == (
        "pending",
        ("create_issue", "add_to_project", "set_project_field:F1"),
        ("set_project_field:F2",),
    )
    with (
        journal.request("rc"),
        pytest.raises(cw.JournalConflict, match="pending steps"),
    ):
        journal.reserve("d", ("s",), REF.issue_id)

    resumed = RecordingClient()
    with journal.request("rm", origin="v:o2"):
        assert create(client=resumed) == REF
    [(method, query, variables)] = resumed.calls
    assert (method, query) == ("graphql", cw.SET_FIELD)
    assert variables == {
        "project": "P",
        "item": "ITEM",
        "field": "F2",
        "value": {"text": "2"},
    }
    done = journal.receipt("rm")
    assert done is not None
    assert (done.status, done.pending_steps) == ("completed", ())


def test_journal_conflicts_and_lock_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    journal, client = cw.IssueJournal(), RecordingClient()
    assert journal.root == tmp_path / "journal"
    with journal.request("r1"):
        create_issue(client=client)
        with pytest.raises(cw.JournalConflict, match="different input"):
            create_issue(client=client, labels=["changed"])
    revision_conflict = pytest.raises(cw.JournalConflict, match="revision conflict")
    with journal.request("r2", expected_revision=0), revision_conflict:
        journal.reserve("d", ("s",), REF.issue_id)
    with pytest.raises(cw.JournalConflict, match="no active journal request"):
        journal.reserve("d", ("s",), REF.issue_id)
    with journal.request("r3", expected_revision=1):
        assert journal.reserve("d", ("s",), REF.issue_id).revisions["current"] == 1

    with patch("os.open", wraps=os.open) as open_file, journal.lock_ids(["b", "a"]):
        opened = [call.args[0] for call in open_file.call_args_list]
    assert (len(opened), opened) == (2, sorted(opened))
