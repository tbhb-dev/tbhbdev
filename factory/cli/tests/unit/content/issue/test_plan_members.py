"""Verify Plan membership writes against a fake GitHub project."""

import subprocess  # nosec B404
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast, override

import pytest

from tbhbdev.content.issue import plan_members as pm
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.content.model import Refused

if TYPE_CHECKING:
    from collections.abc import Generator, Sequence
    from pathlib import Path

    from tbhbdev.support.json import Json

PLAN = IssueRef("example", "demo", 1)


def _ref(number: int) -> IssueRef:
    return IssueRef("example", "demo", number)


@dataclass
class FakeProject:
    """Issues by path, the plan's member order and every mutating call."""

    order: list[int] = field(default_factory=list)
    parents: dict[int, bool] = field(default_factory=dict)
    writes: list[tuple[str, str]] = field(default_factory=list)
    issue_type: str = "Plan"

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        _, _, number = path.partition("/issues/")
        number, _, tail = number.partition("/")
        tail = tail.partition("?")[0]
        if method != "GET":
            self.writes.append((method, tail))
            return self._write(tail, cast("Json", payload))
        if tail == "sub_issues":
            return cast("Json", cast("object", [{"id": 100 + n} for n in self.order]))
        kind = {"type": {"name": self.issue_type}}
        parent = {"parent_issue_url": "x"} if self.parents.get(int(number)) else {}
        return {"id": 100 + int(number), **(kind if number == "1" else parent)}

    def _write(self, tail: str, payload: Json) -> Json:
        member = cast("int", payload["sub_issue_id"]) - 100
        if tail == "sub_issues":
            self.order.append(member)
        elif tail == "sub_issue":
            self.order.remove(member)
        else:
            self.order.remove(member)
            key = "before_id" if "before_id" in payload else "after_id"
            anchor = self.order.index(cast("int", payload[key]) - 100)
            self.order.insert(anchor + (key == "after_id"), member)
        return {}

    def graphql(self, query: str, variables: Json) -> Json:
        raise AssertionError((query, variables))


def _write(
    project: FakeProject, op: str, number: int, rank: int | None = None, **kw: object
) -> Json:
    change = pm.PlanChange(op, _ref(number), rank, cast("str | None", kw.get("guard")))
    return pm.write_members(PLAN, change, client=project)


def test_append_reorder_and_drop_read_the_order_back() -> None:
    project = FakeProject(order=[2, 3])

    appended = _write(project, "append", 4)
    assert project.order == [2, 3, 4]
    assert appended["members"] == [102, 103, 104]

    inserted = _write(project, "append", 5, 1)
    assert project.order == [5, 2, 3, 4]
    assert inserted["members"] == [105, 102, 103, 104]

    moved = _write(project, "reorder", 4, 2, guard=inserted["revision"])
    assert project.order == [5, 4, 2, 3]

    dropped = _write(project, "drop", 2)
    assert project.order == [5, 4, 3]
    assert dropped["revision"] == pm.revision([105, 104, 103])
    assert moved["revision"] != dropped["revision"]


@pytest.mark.parametrize(
    ("op", "number", "rank", "message"),
    [
        ("append", 2, None, "already a member"),
        ("append", 3, 0, "rank 0 is outside 1..3"),
        ("append", 3, 4, "rank 4 is outside 1..3"),
        ("append", 1, None, "its own member"),
        ("append", 8, None, "already has a parent"),
        ("reorder", 2, 3, "rank 3 is outside 1..2"),
        ("reorder", 2, None, "needs a rank"),
        ("reorder", 5, 1, "is not a member"),
        ("drop", 5, None, "is not a member"),
    ],
)
def test_bad_changes_are_refused_without_writing(
    op: str, number: int, rank: int | None, message: str
) -> None:
    project = FakeProject(order=[2, 6], parents={8: True})
    with pytest.raises(Refused, match=message):
        _write(project, op, number, rank)
    assert project.writes == []
    assert project.order == [2, 6]


def test_missing_member_and_non_plan_and_stale_revision_write_nothing() -> None:
    project = FakeProject(order=[2])
    with pytest.raises(Refused, match="stale membership"):
        _write(project, "drop", 2, guard="000000000000")
    project.issue_type = "Task"
    with pytest.raises(Refused, match="must be a Plan"):
        _write(project, "append", 3)
    assert project.writes == []


@dataclass
class IgnoringProject(FakeProject):
    """A project that accepts membership writes without applying them."""

    @override
    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if method != "GET" and not path.endswith("/priority"):
            return {}
        return super().rest(method, path, payload)


@pytest.mark.parametrize(("op", "number"), [("append", 4), ("drop", 2)])
def test_read_back_that_misses_the_change_fails(op: str, number: int) -> None:
    project = IgnoringProject(order=[2, 3])
    with pytest.raises(RuntimeError, match=f"does not show the {op}"):
        _write(project, op, number)


@dataclass
class RacingProject(FakeProject):
    """A project where another member is added after the first order read."""

    reads: int = 0

    @override
    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        found = super().rest(method, path, payload)
        if method == "GET" and path.partition("?")[0].endswith("/sub_issues"):
            self.reads += 1
            if self.reads == 1:
                self.order.append(7)
        return found


def test_ranked_append_places_the_member_after_a_concurrent_addition() -> None:
    project = RacingProject(order=[2, 3])
    result = _write(project, "append", 4, 3)
    assert project.order == [2, 3, 4, 7]
    assert result["members"] == [102, 103, 104, 107]


def test_ranked_append_at_the_requested_rank_skips_the_reorder_call() -> None:
    project = FakeProject(order=[2, 3])
    result = _write(project, "append", 4, 3)
    assert project.order == [2, 3, 4]
    assert result["members"] == [102, 103, 104]
    assert project.writes == [("POST", "sub_issues")]


def test_link_of_a_member_that_is_already_linked_sends_nothing(tmp_path: Path) -> None:
    project = FakeProject(order=[2])
    journal = IssueJournal(root=tmp_path / "journal")
    advance = journal.advance

    def lose(receipt: object, step: str, *args: object, **kw: object) -> object:
        if step == "link_sub_issue":
            message = "crashed before recording the link"
            raise RuntimeError(message)
        return advance(receipt, step, *args, **kw)  # type: ignore[arg-type]

    journal.advance = lose  # type: ignore[method-assign]
    with journal.request("r1"), pytest.raises(RuntimeError, match="crashed"):
        _write(project, "append", 4)
    assert project.writes == [("POST", "sub_issues")]

    resumed = IssueJournal(root=journal.root)
    with resumed.request("r1"):
        _write(project, "append", 4)
    assert project.writes == [("POST", "sub_issues")]
    assert project.order == [2, 4]


def test_dry_run_names_the_steps_and_the_order_that_validation_read() -> None:
    project = RacingProject(order=[2, 3])
    guard = pm.revision([102, 103])
    change = pm.PlanChange("append", _ref(4), 1, guard)
    result = pm.write_members(PLAN, change, client=project, dry_run=True)
    assert result["steps"] == ["resolve_member", "link_sub_issue", "reorder_sub_issue"]
    assert result["revision"] == guard
    assert project.writes == []


@dataclass
class RejectingProject(FakeProject):
    """A project whose link write GitHub rejects."""

    @override
    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if method == "POST":
            raise subprocess.CalledProcessError(
                1, "gh", stderr="gh: Unprocessable Entity (HTTP 422)"
            )
        return super().rest(method, path, payload)


def test_rejected_link_releases_the_reservation_for_the_next_write(
    tmp_path: Path,
) -> None:
    journal = IssueJournal(root=tmp_path / "journal")
    with (
        journal.request("r1", release_rejected=True),
        pytest.raises(subprocess.CalledProcessError),
    ):
        _write(RejectingProject(order=[2]), "append", 4)
    assert journal.receipt("r1") is None

    project = FakeProject(order=[2])
    with journal.request("r2"):
        _write(project, "append", 4)
    assert project.order == [2, 4]


def test_crashed_write_resumes_at_its_first_unfinished_step(tmp_path: Path) -> None:
    project = FakeProject(order=[2, 3])
    journal = IssueJournal(root=tmp_path / "journal")
    advance = journal.advance

    def crash(receipt: object, step: str, *args: object, **kw: object) -> object:
        updated = advance(receipt, step, *args, **kw)  # type: ignore[arg-type]
        if step == "link_sub_issue":
            message = "crashed after recording the link"
            raise RuntimeError(message)
        return updated

    journal.advance = crash  # type: ignore[method-assign]
    with journal.request("r1"), pytest.raises(RuntimeError, match="crashed"):
        _write(project, "append", 4, 1)
    assert project.order == [2, 3, 4]
    assert journal.receipt("r1").pending_steps == ("reorder_sub_issue",)  # type: ignore[union-attr]

    resumed = IssueJournal(root=journal.root)
    with resumed.request("r1"):
        done = _write(project, "append", 4, 1)
    assert project.order == [4, 2, 3]
    assert done["members"] == [104, 102, 103]
    assert [w for w in project.writes if w[1] == "sub_issues"] == [
        ("POST", "sub_issues")
    ]
    receipt = resumed.receipt("r1")
    assert receipt is not None
    assert receipt.status == "completed"
    assert receipt.completed_steps == (
        "resolve_member",
        "link_sub_issue",
        "reorder_sub_issue",
    )


def test_read_back_runs_while_the_journal_lock_is_held(tmp_path: Path) -> None:
    journal = IssueJournal(root=tmp_path / "journal")
    held: list[int] = []
    depth = [0]
    lock_ids = journal.lock_ids

    @contextmanager
    def counting(ids: Sequence[str]) -> Generator[None]:
        depth[0] += 1
        try:
            with lock_ids(ids):
                yield
        finally:
            depth[0] -= 1

    class Watching(FakeProject):
        @override
        def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
            if method == "GET" and path.endswith("/sub_issues?per_page=100"):
                held.append(depth[0])
            return super().rest(method, path, payload)

    journal.lock_ids = counting  # type: ignore[method-assign]
    with journal.request("r1"):
        _write(Watching(order=[2]), "append", 4)
    assert held[-1] > 0
