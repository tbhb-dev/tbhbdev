"""Issue writes refuse secrets before any write, and Plan writes read the order back."""

import subprocess
from dataclasses import dataclass, field
from typing import cast
lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.content import issue_client
from tbhbdev.content import issues as cw
from tbhbdev.content.issue import plan_members as pm
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.model import Refused
lazy from tbhbdev.support.json import Json


class Client:
    def __init__(self) -> None:
        self.writes: list[str] = []

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if (method, path) == ("GET", "/repos/example/demo"):
            return {"visibility": "private", "full_name": "example/demo"}
        self.writes.append(f"{method} {path} {payload}")
        return {}

    def graphql(self, query: str, variables: Json) -> Json:
        self.writes.append(f"{query} {variables}")
        return {}


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize("dry_run", [False, True])
def test_a_change_body_carrying_a_secret_is_refused(
    mocker: MockerFixture, dry_run: bool
) -> None:
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    body = (
        "# Rotate the edge certificate on the proxy\n\n"
        "## Change\n\nInstall the new certificate and reload the proxy service.\n\n"
        "## Rollback\n\nRestore the previous certificate and reload the proxy.\n\n"
        f"## Approver\n\nThe operations lead approved it. Token: {token}\n"
    )

    def scan(text: str, what: str, **_kwargs: object) -> None:
        if token in text:
            raise cw.secret_scan.FindingRefusal(what, [(9, "github-pat")])

    mocker.patch.object(cw.secret_scan, "scan", autospec=True, side_effect=scan)
    client = Client()
    with pytest.raises(cw.Refused, match="github-pat on line 9") as refusal:
        cw.create_issue(
            "example/demo",
            "Rotate the edge certificate on the proxy",
            body,
            issue_type="Change",
            client=client,
            dry_run=dry_run,
        )
    assert token not in str(refusal.value)
    assert client.writes == []


def test_status_move_note_labels_do_not_reach_vale(mocker: MockerFixture) -> None:
    vale = mocker.patch.object(
        issue_client, "vale_errors", autospec=True, return_value=[]
    )
    note = "Work status: Todo\nReason: Verify it.\n\nactor"
    issue_client.check_private_and_prose(note, "issue comment", "PRIVATE")
    vale.assert_called_once_with("\nReason  Verify it.\n\nactor")


def test_unavailable_vale_refuses_prose_without_echoing_text(
    mocker: MockerFixture,
) -> None:
    mocker.patch.object(
        issue_client, "vale_errors", autospec=True, side_effect=FileNotFoundError
    )
    with pytest.raises(cw.Refused, match=r"^cannot check issue body for prose$"):
        issue_client.check_private_and_prose("Secret text", "issue body", "PUBLIC")


PLAN = issue_client.IssueRef("example", "demo", 1)


@dataclass
class PlanProject:
    """Issues by path, the plan's member order and every mutating call."""

    order: list[int] = field(default_factory=list)
    parents: dict[int, bool] = field(default_factory=dict)
    writes: list[tuple[str, str]] = field(default_factory=list)
    reads: int = 0
    racing: bool = False
    kind: str = "Plan"

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        number, _, tail = path.partition("/issues/")[2].partition("/")
        tail = tail.partition("?")[0]
        if method != "GET":
            self.writes.append((method, tail))
            return self._write(tail, cast("Json", payload))
        if tail == "sub_issues":
            self.reads += 1
            if self.racing and self.reads == 1:
                self.order.append(7)
            return cast("Json", cast("object", [{"id": 100 + n} for n in self.order]))
        parent = {"parent_issue_url": "x"} if self.parents.get(int(number)) else {}
        return {"id": 100 + int(number), **({"type": {"name": self.kind}} | parent)}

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


def plan_write(
    project: PlanProject, op: str, number: int, rank: int | None = None, guard: str = ""
) -> Json:
    change = pm.PlanChange(
        op, issue_client.IssueRef("example", "demo", number), rank, guard or None
    )
    return pm.write_members(PLAN, change, client=cast("issue_client.Client", project))


def test_plan_members_append_reorder_and_drop_read_the_order_back() -> None:
    project = PlanProject(order=[2, 3])
    assert plan_write(project, "append", 4, 3)["members"] == [102, 103, 104]
    assert project.writes == [("POST", "sub_issues")]
    inserted = plan_write(project, "append", 5, 1)
    assert project.order == [5, 2, 3, 4]
    plan_write(project, "reorder", 4, 2, guard=cast("str", inserted["revision"]))
    assert project.order == [5, 4, 2, 3]
    dropped = plan_write(project, "drop", 2)
    assert dropped["revision"] == pm.revision([105, 104, 103])


@pytest.mark.parametrize(
    ("op", "number", "rank", "message"),
    [
        ("append", 2, None, "already a member"),
        ("append", 3, 4, "rank 4 is outside 1..3"),
        ("append", 1, None, "its own member"),
        ("append", 8, None, "already has a parent"),
        ("reorder", 2, None, "needs a rank"),
        ("drop", 5, None, "is not a member"),
    ],
)
def test_plan_members_refuses_bad_changes_without_writing(
    op: str, number: int, rank: int | None, message: str
) -> None:
    project = PlanProject(order=[2, 6], parents={8: True})
    with pytest.raises(Refused, match=message):
        plan_write(project, op, number, rank)
    with pytest.raises(Refused, match="stale membership"):
        plan_write(project, "drop", 2, guard="000000000000")
    project.kind = "Task"
    with pytest.raises(Refused, match="must be a Plan"):
        plan_write(project, "append", 4)
    assert project.writes == []


def test_plan_members_read_back_that_misses_the_change_fails() -> None:
    project = PlanProject(order=[2, 3])
    rest = project.rest
    project.rest = lambda m, p, d=None: rest(m, p, d) if m == "GET" else {}  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="does not show the drop"):
        plan_write(project, "drop", 2)


def test_plan_members_ranked_append_places_after_a_concurrent_addition() -> None:
    project = PlanProject(order=[2, 3], racing=True)
    result = plan_write(project, "append", 4, 3)
    assert project.order == [2, 3, 4, 7]
    assert result["members"] == [102, 103, 104, 107]


def test_plan_members_dry_run_names_the_steps_and_the_order_read() -> None:
    project = PlanProject(order=[2, 3])
    guard = pm.revision([102, 103])
    change = pm.PlanChange(
        "append", issue_client.IssueRef("example", "demo", 4), 1, guard
    )
    result = pm.write_members(
        PLAN, change, client=cast("issue_client.Client", project), dry_run=True
    )
    assert result["steps"] == ["resolve_member", "link_sub_issue", "reorder_sub_issue"]
    assert result["revision"] == guard
    assert project.writes == []


def test_plan_members_rejected_link_releases_the_reservation(tmp_path: Path) -> None:
    project = PlanProject(order=[2])
    rest = project.rest

    def reject(method: str, path: str, payload: Json | None = None) -> Json:
        if method == "POST":
            raise subprocess.CalledProcessError(
                1, "gh", stderr="gh: Unprocessable Entity (HTTP 422)"
            )
        return rest(method, path, payload)

    project.rest = reject  # type: ignore[method-assign]
    journal = IssueJournal(root=tmp_path / "journal")
    with (
        journal.request("r1", release_rejected=True),
        pytest.raises(subprocess.CalledProcessError),
    ):
        plan_write(project, "append", 4)
    assert journal.receipt("r1") is None


def test_plan_members_crashed_write_resumes_at_its_first_unfinished_step(
    tmp_path: Path,
) -> None:
    project = PlanProject(order=[2, 3])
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
        plan_write(project, "append", 4, 1)
    assert project.order == [2, 3, 4]

    with IssueJournal(root=journal.root).request("r1"):
        done = plan_write(project, "append", 4, 1)
    assert done["members"] == [104, 102, 103]
    assert [w for w in project.writes if w[1] == "sub_issues"] == [
        ("POST", "sub_issues")
    ]


def test_plan_members_resumed_link_that_already_landed_is_not_sent_again(
    tmp_path: Path,
) -> None:
    project = PlanProject(order=[2])
    journal = IssueJournal(root=tmp_path / "journal")
    advance = journal.advance

    def lose(receipt: object, step: str, *args: object, **kw: object) -> object:
        if step == "link_sub_issue":
            message = "crashed before recording the link"
            raise RuntimeError(message)
        return advance(receipt, step, *args, **kw)  # type: ignore[arg-type]

    journal.advance = lose  # type: ignore[method-assign]
    with journal.request("r1"), pytest.raises(RuntimeError, match="crashed"):
        plan_write(project, "append", 4)
    with IssueJournal(root=journal.root).request("r1"):
        plan_write(project, "append", 4)
    assert project.writes == [("POST", "sub_issues")]


def test_plan_members_failed_read_back_leaves_the_receipt_pending(
    tmp_path: Path,
) -> None:
    project = PlanProject(order=[2, 3])
    rest = project.rest
    lost = [True]

    def drop_once(method: str, path: str, payload: Json | None = None) -> Json:
        if method == "DELETE" and lost and lost.pop():
            return {}
        return rest(method, path, payload)

    project.rest = drop_once  # type: ignore[method-assign]
    journal = IssueJournal(root=tmp_path / "journal")
    with journal.request("r1"), pytest.raises(RuntimeError, match="drop"):
        plan_write(project, "drop", 2)
    assert (journal.receipt("r1") or pytest.fail("no receipt")).status == "pending"
    with IssueJournal(root=journal.root).request("r1"):
        assert plan_write(project, "drop", 2)["members"] == [103]
    with IssueJournal(root=journal.root).request("r1"):
        assert plan_write(project, "drop", 2)["members"] == [103]
    assert project.writes == [("DELETE", "sub_issue")]


def test_plan_members_completed_replay_returns_the_verified_order(
    tmp_path: Path,
) -> None:
    project = PlanProject(order=[2])
    journal = IssueJournal(root=tmp_path / "journal")
    with journal.request("r1"):
        first = plan_write(project, "drop", 2)
    assert first["members"] == []
    project.order = [3, 2]
    with IssueJournal(root=journal.root).request("r1"):
        again = plan_write(project, "drop", 2)
    assert again["members"] == []
    assert again["revision"] == first["revision"]
    assert project.writes == [("DELETE", "sub_issue")]
