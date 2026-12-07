from dataclasses import dataclass
lazy from pathlib import Path

import pytest

from tbhbdev.content import issue_snapshot as snap

REPO = "example/demo"


@dataclass
class Fake:
    """Two issues, the first with two Work items on separate pages."""

    buffered: list[snap.Change]
    edit_on_page: dict[str, object] | None = None
    broken: tuple[str, int, int] | None = None

    def issues(self, repo: str, page: int) -> list[dict[str, object]]:
        if self.edit_on_page is not None:
            self.buffered.append(snap.Change(repo, 1, self.edit_on_page))
        stored: list[dict[str, object]] = [
            {"number": 1, "title": "old"},
            {"number": 2, "title": "two"},
        ]
        return stored if page == 1 else []

    def work_items(self, repo: str, issue: int, page: int) -> list[dict[str, object]]:
        if self.broken == (repo, issue, page):
            message = "page failed"
            raise RuntimeError(message)
        if issue != 1 or page > 2:
            return []
        return [{"number": page, "title": f"item {page}"}]


def store(
    tmp_path: Path, credential: str = "token", access: tuple[str, ...] = (REPO,)
) -> snap.Snapshot:
    return snap.Snapshot(tmp_path / "snap.db", snap.scope_key(credential, access))


def test_edit_during_bootstrap_is_published(tmp_path: Path) -> None:
    buffered: list[snap.Change] = []
    source = Fake(buffered, edit_on_page={"number": 1, "title": "new"})
    db = store(tmp_path)

    db.bootstrap(source, [REPO], buffered)

    assert db.issues(REPO)[1]["title"] == "new"
    assert db.issues(REPO)[2]["title"] == "two"
    assert [item["title"] for item in db.work_items(REPO, 1)] == ["item 1", "item 2"]


def test_buffered_delete_removes_the_issue_and_its_work_items(tmp_path: Path) -> None:
    db = store(tmp_path)

    db.bootstrap(Fake([]), [REPO], [snap.Change(REPO, 1, None)])

    assert list(db.issues(REPO)) == [2]
    assert db.work_items(REPO, 1) == []


def test_failed_nested_page_publishes_nothing(tmp_path: Path) -> None:
    db = store(tmp_path)
    db.bootstrap(Fake([]), [REPO], [])
    failing = Fake([], broken=(REPO, 1, 2))

    with pytest.raises(RuntimeError, match="page failed"):
        db.bootstrap(
            failing, [REPO], [snap.Change(REPO, 2, {"number": 2, "title": "x"})]
        )

    assert db.issues(REPO)[2]["title"] == "two"
    assert len(db.work_items(REPO, 1)) == 2


def test_failed_first_bootstrap_leaves_the_store_empty(tmp_path: Path) -> None:
    db = store(tmp_path)

    with pytest.raises(RuntimeError, match="page failed"):
        db.bootstrap(Fake([], broken=(REPO, 1, 1)), [REPO], [])

    assert db.issues(REPO) == {}


def test_another_access_set_does_not_see_the_rows(tmp_path: Path) -> None:
    store(tmp_path).bootstrap(Fake([]), [REPO], [])

    assert store(tmp_path, access=(REPO, "example/other")).issues(REPO) == {}
    assert store(tmp_path, credential="other").issues(REPO) == {}
    assert set(store(tmp_path).issues(REPO)) == {1, 2}


def test_scope_key_ignores_access_order() -> None:
    assert snap.scope_key("t", ["b", "a"]) == snap.scope_key("t", ("a", "b", "a"))
