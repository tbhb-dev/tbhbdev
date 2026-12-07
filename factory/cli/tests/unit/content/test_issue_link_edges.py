import pytest

from tbhbdev.content import issue_link_edges as edges
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.content_model import Json, Refused

CHILD = IssueRef("example", "demo", 1)
OTHER = IssueRef("example", "demo", 2)
CLOSED_PR = IssueRef("example", "demo", 8)
MERGED_PR = IssueRef("example", "demo", 9)


class Fake:
    """Serve issue reads and record every write."""

    def __init__(self) -> None:
        self.writes: list[tuple[str, str, Json | None]] = []

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if method != "GET":
            self.writes.append((method, path, payload))
            return {}
        if path == "/repos/example/demo":
            return {"full_name": "example/demo", "visibility": "public"}
        if path.endswith("/dependencies/blocked_by?per_page=100"):
            return []  # type: ignore[return-value]
        number = int(path.rsplit("/", 1)[1])
        issue: Json = {"id": 1000 + number, "url": path, "type": {"name": "Task"}}
        if path.startswith("/repos/example/demo/pulls/"):
            return {"merged": number == MERGED_PR.number}
        if number >= CLOSED_PR.number:
            issue |= {"state": "closed", "pull_request": {}}
        if number == OTHER.number:
            issue["type"] = {"name": "Feature"}
        return issue

    def graphql(self, query: str, variables: Json) -> Json:
        raise AssertionError((query, variables))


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
        (
            edges.Kind.DUPLICATE,
            ("duplicate_of", "duplicates"),
            (
                "PATCH",
                "/repos/example/demo/issues/1",
                {"state": "closed", "state_reason": "duplicate", "duplicate_of": 2},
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
        (
            edges.Kind.DUPLICATE,
            "PATCH",
            "/repos/example/demo/issues/1",
            {"state": "open", "duplicate_of": None},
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
