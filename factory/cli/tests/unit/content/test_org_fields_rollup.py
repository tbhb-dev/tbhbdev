# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

from dataclasses import dataclass, field
from typing import cast

import pytest

from tbhbdev.content import issue_client, issue_roll_up, issues
from tbhbdev.content.issues import TransitionContext
from tbhbdev.content_model import Json

pytestmark = pytest.mark.usefixtures("private_issue_scans")

WORK_STATUS: Json = {
    "id": "F_WS",
    "name": "Work status",
    "options": [{"id": status, "name": status} for status in issues.OPEN_WORK_STATUSES],
}

API = "https://api.github.com/repos/example/demo/issues"
# number: (type, parent, state, Work status, Readiness)
TREE = {
    1: ("Initiative", None, "open", "Todo", "Ready"),
    2: ("Epic", 1, "open", "Todo", "Ready"),
    3: ("Feature", 2, "open", "Todo", "Ready"),
    4: ("Task", 3, "open", "Todo", "Ready"),
    5: ("Epic", 1, "open", "Todo", "Ready"),
    6: ("Task", 5, "open", "Todo", "Ready"),
    7: ("Epic", 1, "open", "Backlog", "Ready"),
    8: ("Task", 7, "closed", "In progress", "Ready"),
    9: ("Epic", 1, "open", "Todo", "Draft"),
    10: ("Task", 9, "open", "In review", "Ready"),
    11: ("Epic", 1, "open", "In progress", "Ready"),
    12: ("Task", 11, "open", "In progress", "Ready"),
}


@dataclass
class TreeClient:
    """Serve a fixed issue tree and record each Work status write by issue."""

    tree: dict[int, tuple[str, int | None, str, str, str]] = field(
        default_factory=lambda: dict(TREE)
    )
    moves: list[tuple[int, str]] = field(default_factory=list)
    comments: list[int] = field(default_factory=list)

    def _issue(self, number: int) -> Json:
        kind, parent, state, _, _ = self.tree[number]
        parent_url = f"{API}/{parent}" if parent else None
        return {
            "node_id": f"N{number}",
            "url": f"{API}/{number}",
            "type": {"name": kind},
            "state": state,
            "parent_issue_url": parent_url,
        }

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if path == "/repos/example/demo":
            return {"visibility": "private", "full_name": "example/demo"}
        number = int(path.split("/")[5])
        if path.endswith("/comments"):
            self.comments.append(number)
        elif method == "PATCH":
            assert payload is not None
            assert payload["state"] == "closed"
            self.tree[number] = (
                *self.tree[number][:2],
                "closed",
                *self.tree[number][3:],
            )
        elif path.endswith("/sub_issues?per_page=100&page=1"):
            children = [n for n, node in self.tree.items() if node[1] == number]
            return cast("Json", cast("object", [self._issue(n) for n in children]))
        return {"id": 900, **self._issue(number)}

    def graphql(self, query: str, variables: Json) -> Json:
        if "issueFields(" in query:
            return {"data": {"organization": {"issueFields": {"nodes": [WORK_STATUS]}}}}
        if "issueFieldValues(" in query:
            _, _, _, work, ready = self.tree[cast("int", variables["number"])]
            nodes = [
                {"selected": ready, "field": {"name": "Readiness"}},
                {"selected": work, "field": {"name": "Work status"}},
            ]
            issue = {"issueFieldValues": {"nodes": nodes}}
            return {"data": {"repository": {"issue": issue}}}
        number = int(cast("str", variables["issue"])[1:])
        entry = cast("list[Json]", variables["fields"])[0]
        status = cast("str", entry["singleSelectOptionId"])
        self.moves.append((number, status))
        kind, parent, state, _, ready = self.tree[number]
        self.tree[number] = (kind, parent, state, status, ready)
        return {}


def _start_task(client: TreeClient, how: str) -> None:
    ctx = TransitionContext(client=client)
    if how == "move":
        issues.move_issue(
            issues.IssueRef("example", "demo", 4), "In progress", "R", ctx=ctx
        )
    else:
        issues.close_issue(
            issues.IssueRef("example", "demo", 4), "not-planned", client=client
        )


@pytest.mark.parametrize("how", ["move", "close"])
def test_starting_or_closing_a_sub_issue_rolls_up_ready_ancestors(how: str) -> None:
    client = TreeClient()
    _start_task(client, how)
    expected = [(4, "In progress")] if how == "move" else []
    assert client.moves == [*expected, (2, "In progress"), (1, "In progress")]
    assert client.comments[-2:] == [2, 1]


def test_other_moves_do_not_roll_up() -> None:
    client = TreeClient()
    ctx = TransitionContext(client=client)
    issues.move_issue(issues.IssueRef("example", "demo", 4), "In review", "R", ctx=ctx)
    assert client.moves == [(4, "In review")]


def test_repair_moves_only_ready_ancestors_of_started_work() -> None:
    client = TreeClient()
    client.tree[4] = ("Task", 3, "open", "In progress", "Ready")
    root = issues.IssueRef("example", "demo", 1)
    assert issues.repair_roll_up(root, client=client) == [
        "example/demo#2",
        "example/demo#1",
    ]
    assert client.moves == [(2, "In progress"), (1, "In progress")]
    assert issues.repair_roll_up(root, client=client) == []
    assert len(client.moves) == 2
    assert {n: client.tree[n][2:4] for n in (5, 7, 9)} == {
        5: ("open", "Todo"),
        7: ("open", "Backlog"),
        9: ("open", "Todo"),
    }


def test_sub_issues_follow_pages_until_a_short_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(issue_roll_up, "_PAGE_SIZE", 1)
    pages: dict[int, list[Json]] = {1: [{"url": f"{API}/2"}], 2: list[Json]()}
    paths: list[str] = []

    class Pager:
        def rest(self, _method: str, path: str) -> object:
            paths.append(path)
            return pages[int(path.rsplit("=", 1)[1])]

    ref = issues.IssueRef("example", "demo", 1)
    found = issue_roll_up.sub_issues(cast("issue_client.Client", Pager()), ref)
    assert [r.number for r in found] == [2]
    assert len(paths) == 2
