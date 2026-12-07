import subprocess
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev.content import issue_link_edges as edges
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.content_model import Json, Refused

if TYPE_CHECKING:
    from collections.abc import Callable

CHILD = IssueRef("example", "demo", 1)
OTHER = IssueRef("example", "demo", 2)
CLOSED_PR = IssueRef("example", "demo", 8)
MERGED_PR = IssueRef("example", "demo", 9)


def node(number: int) -> str:
    return f"I_node_{number}"


class Fake:
    """Serve issue reads, record REST writes, and apply the duplicate mutations."""

    def __init__(self) -> None:
        self.writes: list[tuple[str, str, Json | None]] = []
        self.calls: list[tuple[str, Json]] = []
        self.canonical: dict[str, str] = {}
        self.closed: set[str] = set()
        self.fail = False

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if method != "GET":
            self.writes.append((method, path, payload))
            return {}
        if path == "/repos/example/demo":
            return {"full_name": "example/demo", "visibility": "public"}
        if path.endswith("/dependencies/blocked_by?per_page=100"):
            return []  # type: ignore[return-value]
        number = int(path.rsplit("/", 1)[1])
        issue: Json = {
            "id": 1000 + number,
            "node_id": node(number),
            "url": path,
            "updated_at": "v1",
            "type": {"name": "Task"},
        }
        if path.startswith("/repos/example/demo/pulls/"):
            return {"merged": number == MERGED_PR.number}
        if number >= CLOSED_PR.number:
            issue |= {"state": "closed", "pull_request": {}}
        if number == OTHER.number:
            issue["type"] = {"name": "Feature"}
        return issue

    def graphql(self, query: str, variables: Json) -> Json:
        if self.fail:
            message = "GitHub GraphQL write failed"
            raise RuntimeError(message)
        sent = cast("dict[str, str]", variables["input"])
        record: Json = dict(sent)
        if "closeIssue(" in query:
            assert sent.keys() == {"issueId", "stateReason", "duplicateIssueId"}
            assert sent["stateReason"] == "DUPLICATE"
            self.calls.append(("closeIssue", record))
            self.closed.add(sent["issueId"])
            self.canonical[sent["issueId"]] = sent["duplicateIssueId"]
            return {"data": {"closeIssue": {"issue": {"state": "CLOSED"}}}}
        if "unmarkIssueAsDuplicate(" in query:
            assert sent.keys() == {"duplicateId", "canonicalId"}
            self.calls.append(("unmarkIssueAsDuplicate", record))
            if self.canonical.get(sent["duplicateId"]) != sent["canonicalId"]:
                message = "GitHub GraphQL write failed"
                raise RuntimeError(message)
            del self.canonical[sent["duplicateId"]]
            state = "CLOSED" if sent["duplicateId"] in self.closed else "OPEN"
            return {"data": {"unmarkIssueAsDuplicate": {"duplicate": {"state": state}}}}
        assert "reopenIssue(" in query
        assert sent.keys() == {"issueId"}
        self.calls.append(("reopenIssue", record))
        self.closed.discard(sent["issueId"])
        return {"data": {"reopenIssue": {"issue": {"state": "OPEN"}}}}


@pytest.mark.parametrize(
    ("kind", "directions", "write"),
    [
        (
            edges.Kind.PARENT,
            ("parent", "sub_issue"),
            ("POST", "/repos/example/demo/issues/2/sub_issues", {"sub_issue_id": 1001}),
        ),
        (
            edges.Kind.BLOCKER,
            ("blocked_by", "blocks"),
            (
                "POST",
                "/repos/example/demo/issues/1/dependencies/blocked_by",
                {"issue_id": 1002},
            ),
        ),
    ],
)
def test_v2_set_edge_returns_both_endpoints_and_directions(
    kind: edges.Kind, directions: tuple[str, str], write: tuple[str, str, Json]
) -> None:
    api = Fake()
    edge = edges.set_edge(api, kind, CHILD, OTHER)
    assert edge == edges.Edge(kind, CHILD, OTHER, *directions)
    assert api.writes == [write]


@pytest.mark.parametrize(
    ("kind", "method", "path", "payload"),
    [
        (
            edges.Kind.PARENT,
            "DELETE",
            "/repos/example/demo/issues/2/sub_issue",
            {"sub_issue_id": 1001},
        ),
        (
            edges.Kind.BLOCKER,
            "DELETE",
            "/repos/example/demo/issues/1/dependencies/blocked_by/1002",
            None,
        ),
    ],
)
def test_v2_remove_edge_returns_both_endpoints_and_directions(
    kind: edges.Kind, method: str, path: str, payload: Json | None
) -> None:
    api = Fake()
    edge = edges.remove_edge(api, kind, CHILD, OTHER)
    assert (edge.kind, edge.issue, edge.target) == (kind, CHILD, OTHER)
    assert api.writes == [(method, path, payload)]


def test_set_duplicate_closes_the_issue_against_the_canonical_node() -> None:
    api = Fake()
    edge = edges.set_edge(api, edges.Kind.DUPLICATE, CHILD, OTHER)
    assert edge == edges.Edge(
        edges.Kind.DUPLICATE, CHILD, OTHER, "duplicate_of", "duplicates"
    )
    assert api.calls == [
        (
            "closeIssue",
            {
                "issueId": node(1),
                "stateReason": "DUPLICATE",
                "duplicateIssueId": node(2),
            },
        )
    ]
    assert api.canonical == {node(1): node(2)}
    assert api.writes == []


def test_remove_duplicate_clears_the_relationship_and_reopens_the_issue() -> None:
    api = Fake()
    edges.set_edge(api, edges.Kind.DUPLICATE, CHILD, OTHER)
    api.calls.clear()
    edge = edges.remove_edge(api, edges.Kind.DUPLICATE, CHILD, OTHER)
    assert (edge.kind, edge.issue, edge.target) == (edges.Kind.DUPLICATE, CHILD, OTHER)
    assert api.calls == [
        ("unmarkIssueAsDuplicate", {"duplicateId": node(1), "canonicalId": node(2)}),
        ("reopenIssue", {"issueId": node(1)}),
    ]
    assert api.canonical == {}
    assert api.closed == set()
    assert api.writes == []


def test_remove_duplicate_does_not_reopen_an_issue_the_unmark_left_open() -> None:
    api = Fake()
    api.canonical[node(1)] = node(2)
    edges.remove_edge(api, edges.Kind.DUPLICATE, CHILD, OTHER)
    assert [name for name, _ in api.calls] == ["unmarkIssueAsDuplicate"]


def test_remove_duplicate_of_another_canonical_raises_and_changes_nothing() -> None:
    api = Fake()
    api.canonical[node(1)] = node(3)
    api.closed.add(node(1))
    with pytest.raises(RuntimeError, match="GraphQL write failed"):
        edges.remove_edge(api, edges.Kind.DUPLICATE, CHILD, OTHER)
    assert api.canonical == {node(1): node(3)}
    assert api.closed == {node(1)}


@pytest.mark.parametrize("write", [edges.set_edge, edges.remove_edge])
def test_a_failed_duplicate_write_propagates(
    write: Callable[[Fake, edges.Kind, IssueRef, IssueRef], edges.Edge],
) -> None:
    api = Fake()
    api.fail = True
    with pytest.raises(RuntimeError, match="GraphQL write failed"):
        write(api, edges.Kind.DUPLICATE, CHILD, OTHER)
    assert api.canonical == {}
    assert api.writes == []


def test_a_failed_check_writes_nothing() -> None:
    api = Fake()
    with pytest.raises(Refused, match="cannot depend on itself"):
        edges.set_edge(api, edges.Kind.BLOCKER, CHILD, CHILD)
    with pytest.raises(Refused, match="cannot be its own duplicate"):
        edges.set_edge(api, edges.Kind.DUPLICATE, CHILD, CHILD)
    assert api.writes == []


def test_v1_only_a_merged_pull_request_satisfies_a_prerequisite() -> None:
    api = Fake()
    assert not edges.satisfied(api, CLOSED_PR)
    assert edges.satisfied(api, MERGED_PR)


def test_a_closed_issue_blocker_is_satisfied_and_an_open_one_is_not() -> None:
    api = Fake()
    assert not edges.satisfied(api, OTHER)


@pytest.mark.parametrize(
    "kind", [edges.Kind.PARENT, edges.Kind.BLOCKER, edges.Kind.DUPLICATE]
)
def test_set_edge_refuses_stale_version(kind: edges.Kind) -> None:
    api = Fake()
    with pytest.raises(Refused, match="changed since it was read"):
        edges.set_edge(api, kind, CHILD, OTHER, versions={CHILD.issue_id: "v0"})
    assert api.writes == []
    assert api.calls == []


def test_set_duplicate_refuses_unreadable_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = Fake()

    def missing_gh(method: str, path: str, payload: Json | None = None) -> Json:
        if path == OTHER.path:
            raise subprocess.CalledProcessError(1, ["gh"])
        return Fake.rest(api, method, path, payload)

    monkeypatch.setattr(api, "rest", missing_gh)
    with pytest.raises(Refused, match="cannot read"):
        edges.set_edge(api, edges.Kind.DUPLICATE, CHILD, OTHER)
    assert api.calls == []
