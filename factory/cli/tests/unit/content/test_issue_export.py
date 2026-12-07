from typing import TYPE_CHECKING, cast

import pytest
from unit.content import snapshot_cases as sc

from tbhbdev.content import issue_export
from tbhbdev.content.issue_journal import IssueJournal
from tbhbdev.content.issue_snapshot import IssueSnapshotStore, SnapshotScope

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tbhbdev.content_model import Json

_ADDRESS = "tbhb-dev/alpha#2"
_MOVED = "tbhb-dev/alpha#3"
_ITEM: Json = {
    "id": "PVTI_1",
    "content": {"number": 1, "repository": {"nameWithOwner": "tbhb-dev/alpha"}},
    "fieldValues": sc.sp([]),
}


class _Api:
    def __init__(
        self, pages: Callable[[], Json], rest: Callable[[], Json] | None = None
    ) -> None:
        self.pages, self.moved = pages, rest

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        assert (method, path, payload) == (
            "GET",
            "/repos/tbhb-dev/alpha/issues/3",
            None,
        )
        if self.moved is None:
            raise RuntimeError(path)
        return self.moved()

    def graphql(self, query: str, variables: Json) -> Json:  # noqa: ARG002
        if "repository(" in query:
            return self.pages()
        return {"data": {"node": {"id": "PVT_WORK", "items": sc.sp([_ITEM])}}}


def _issues() -> Json:
    return sc.snap_repo([sc.snap_issue(1, "Old"), sc.snap_issue(2, "New")])


def _at(value: object, *path: str | int) -> object:
    for key in path:
        if isinstance(key, str):
            value = cast("Json", value)[key]
        else:
            value = cast("list[object]", value)[key]
    return value


def _journal(tmp_path: Path, issue_id: str = _ADDRESS) -> IssueJournal:
    journal = IssueJournal(root=tmp_path / "journal")
    with journal.request("req-1", origin="private-origin-1"):
        receipt = journal.reserve("digest", ["create"], issue_id)
    journal.advance(receipt, "create", issue_id)
    return journal


def _export(
    tmp_path: Path,
    api: _Api,
    journal: IssueJournal,
    since: Json | None = None,
    project: str | None = None,
) -> Json:
    scope = SnapshotScope("cred", ("tbhb-dev/alpha",))
    store = IssueSnapshotStore(tmp_path / "read-cache.sqlite3", scope)
    return issue_export.export_changes(
        api, store, journal, since=since or {}, work_project=project
    )


def test_v1_new_issue_exports_with_the_receipt_origin_without_a_cache(
    tmp_path: Path,
) -> None:
    journal = _journal(tmp_path)
    result = _export(tmp_path, _Api(_issues), journal)
    assert result["complete"] is True
    assert result["w0"] == result["w1"] == {_ADDRESS: 1}
    issue = _at(result, "issues", 0)
    assert len(cast("list[object]", result["issues"])) == 1
    assert _at(issue, "id") == _at(issue, "address") == _ADDRESS
    assert _at(issue, "node_id") == "ISSUE_2"
    assert _at(issue, "origin") == "private-origin-1"
    assert _at(issue, "revisions") == {"req-1": {"base": 0, "current": 1}}
    assert _at(issue, "transitions") == ["create"]
    again = _export(tmp_path, _Api(_issues), journal, {"w1": result["w1"]})
    assert again["issues"] == []


def test_v2_removed_work_member_and_hidden_page(tmp_path: Path) -> None:
    since: Json = {"work_members": ["tbhb-dev/alpha#1", "tbhb-dev/alpha#9"]}
    result = _export(tmp_path, _Api(_issues), _journal(tmp_path), since, "PVT_WORK")
    assert result["complete"] is True
    assert result["removed_work_members"] == ["tbhb-dev/alpha#9"]

    hidden = _export(
        tmp_path, _Api(lambda: sc.snap_repo([], cursor="C1")), _journal(tmp_path)
    )
    assert hidden["complete"] is False
    assert "repeated cursor" in str(_at(hidden, "problems", 0))
    assert _at(hidden, "issues", 0, "origin") == "private-origin-1"
    assert "title" not in cast("Json", _at(hidden, "issues", 0))


@pytest.mark.parametrize(
    ("moved", "problem"),
    [
        (None, "missing from the inventory without a transfer"),
        (lambda: {"repository_url": "https://x/repos/o/gone", "number": 5}, "o/gone#5"),
        (
            lambda: {"repository_url": "https://x/repos/tbhb-dev/alpha", "number": 3},
            "without",
        ),
    ],
)
def test_unexplained_removal_and_inaccessible_transfer_are_incomplete(
    tmp_path: Path, moved: Callable[[], Json] | None, problem: str
) -> None:
    result = _export(tmp_path, _Api(_issues, moved), _journal(tmp_path, _MOVED))
    assert result["complete"] is False
    assert problem in str(_at(result, "problems", 0))


def test_followed_transfer_exports_the_moved_row(tmp_path: Path) -> None:
    def moved() -> Json:
        return {"repository_url": "https://x/repos/tbhb-dev/alpha", "number": 1}

    result = _export(tmp_path, _Api(_issues, moved), _journal(tmp_path, _MOVED))
    assert result["complete"] is True
    assert _at(result, "issues", 0, "address") == "tbhb-dev/alpha#1"
