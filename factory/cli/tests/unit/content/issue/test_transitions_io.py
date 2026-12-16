"""Verify issue transition notes pass Vale and Plan member writes resume."""

import shutil
import subprocess
from dataclasses import dataclass, field
from typing import cast
lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.content import issue_client, issues
from tbhbdev.content.issue import plan_members as pm
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.issues import TransitionContext
from tbhbdev.content.model import Refused
from tbhbdev.support import tools, vale
lazy from tbhbdev.support.json import Json

_REF = issues.IssueRef("example", "demo", 7)
_READY = {"selected": "Ready", "field": {"name": "Readiness"}}
_STATUSES: list[Json] = [
    {"id": f"PS_{name}", "name": name} for name in issues.OPEN_WORK_STATUSES
]
_HAS_VALE = (
    shutil.which("vale") is not None
    and (vale.PACKAGED / vale.PACKAGED_STYLES / "tbhbdev").is_dir()
)


@dataclass
class _Client:
    issue: Json = field(default_factory=lambda: {"state": "open"})
    comments: list[Json] = field(default_factory=list)
    status: str | None = None

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        _ = path
        if method == "POST":
            note: Json = {"id": 900, **(payload or {})}
            self.comments.append(note)
            return note
        if method == "PATCH":
            self.issue["state"] = "open"
        return {
            "node_id": "ISSUE",
            "full_name": "example/demo",
            "visibility": "private",
            **self.issue,
        }

    def graphql(self, query: str, variables: Json) -> Json:
        if "planningStatuses(" in query:
            return {
                "data": {"organization": {"planningStatuses": {"nodes": _STATUSES}}}
            }
        if "setIssueStatus(" in query:
            self.status = cast("str", variables["status"]).removeprefix("PS_")
            return {"data": {"setIssueStatus": {"issue": {"id": variables["issue"]}}}}
        if "issueFieldValues(" in query:
            return {
                "data": {
                    "repository": {"issue": {"issueFieldValues": {"nodes": [_READY]}}}
                }
            }
        status_value = (
            None if self.status is None else {"id": "PS", "name": self.status}
        )
        return {"data": {"repository": {"issue": {"status": status_value}}}}


@pytest.mark.skipif(not _HAS_VALE, reason="vale or the repository rules are missing")
@pytest.mark.parametrize("status", issues.OPEN_WORK_STATUSES)
def test_transition_notes_pass_vale_for_every_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    status: str,
) -> None:
    vale_bin = shutil.which("vale")
    assert vale_bin is not None
    packaged = tmp_path / "packaged"
    shutil.copytree(vale.PACKAGED / vale.PACKAGED_STYLES, packaged / vale.STYLES)
    (packaged / vale.VALE_INI).write_text(
        "StylesPath = .vale\nVocab = project, tbhbdev\n"
        "[*.md]\nBasedOnStyles = Vale, project, tbhbdev\n",
        encoding="utf-8",
    )
    (packaged / vale.PACKAGED_PINS).write_text("[tools]\n", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    mocker.patch.object(vale, "installed_root", autospec=True, return_value=packaged)
    mocker.patch.object(tools, "find_tool", autospec=True, return_value=vale_bin)
    mocker.patch.object(issues, "_scan", autospec=True, return_value=None)
    mocker.patch.object(
        issue_client, "vale_errors", autospec=True, side_effect=vale.errors
    )

    reason = "The reproduction is ready."
    client = _Client()
    ctx = TransitionContext(actor="Generated-by: agent", client=client)
    issues.move_issue(_REF, status, reason, ctx=ctx)
    assert len(client.comments) == 1
    body = str(client.comments[0]["body"])
    assert status in body
    assert reason in body

    reopen_client = _Client(issue={"state": "closed"})
    reopen_ctx = TransitionContext(actor="Closed-by: worker/wf-1", client=reopen_client)
    issues.reopen_issue(_REF, status=status, reason=reason, ctx=reopen_ctx)
    assert len(reopen_client.comments) == 1
    reopen_body = str(reopen_client.comments[0]["body"])
    assert status in reopen_body
    assert reason in reopen_body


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


def test_plan_members_refused_read_back_keeps_the_receipt_of_the_write(
    tmp_path: Path,
) -> None:
    project = PlanProject(order=[2, 3])
    rest = project.rest
    refuse = [False]

    def limited(method: str, path: str, payload: Json | None = None) -> Json:
        if method == "GET" and path.endswith("sub_issues?per_page=100") and refuse[0]:
            raise subprocess.CalledProcessError(
                1, "gh", stderr="gh: rate limit (HTTP 403)"
            )
        result = rest(method, path, payload)
        refuse[0] = refuse[0] or method == "DELETE"
        return result

    project.rest = limited  # type: ignore[method-assign]
    journal = IssueJournal(root=tmp_path / "journal")
    with (
        journal.request("r1", release_rejected=True),
        pytest.raises(RuntimeError, match="read-back of example/demo#1 failed"),
    ):
        plan_write(project, "drop", 2)
    assert journal.receipt("r1") is not None
    refuse[0] = False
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
