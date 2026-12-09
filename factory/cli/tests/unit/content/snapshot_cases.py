from typing import TYPE_CHECKING
lazy from collections.abc import Callable

if TYPE_CHECKING:
    from tbhbdev.content.issue.snapshot import DeliveryEvent, IssueSnapshotStore
    from tbhbdev.content.model import Json


class SnapClient:
    def __init__(self, fn: Callable[[str, Json], Json]) -> None:
        self._fn = fn

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        raise AssertionError((method, path, payload))

    def graphql(self, query: str, variables: Json) -> Json:
        return self._fn(query, variables)


def sp(nodes: list[object], cur: str | None = None) -> Json:
    pi = {"hasNextPage": cur is not None, "endCursor": cur}
    return {"nodes": nodes, "pageInfo": pi}


def snap_issue(
    num: int,
    title: str,
    *,
    more_comments: bool = False,
    issue_type: str | None = None,
) -> Json:
    c: list[object] = [{"id": "IC_1", "body": "First"}] if more_comments else []
    base: Json = {
        "id": f"ISSUE_{num}",
        "number": num,
        "title": title,
        "state": "OPEN",
        "issueType": {"name": issue_type} if issue_type is not None else None,
    }
    e, cur = sp([]), "C1" if more_comments else None
    nested = {"issueFieldValues": e, "labels": e, "comments": sp(c, cur)}
    return base | nested | {"subIssues": e, "blockedBy": e}


def snap_repo(issues: list[object], cursor: str | None = None) -> Json:
    repo = {"nameWithOwner": "tbhb-dev/alpha", "issues": sp(issues, cursor)}
    return {"data": {"repository": repo}}


def v1(store: IssueSnapshotStore, ev: type[DeliveryEvent], q: str, v: Json) -> Json:
    if "repository(" in q:
        if v.get("cursor") is None:
            return snap_repo([snap_issue(1, "Before edit")], cursor="PAGE2")
        patch: Json = {"title": "Edited", "state": "closed"}
        store.deliver(ev("issue", "upsert", "tbhb-dev/alpha#1", patch))
        return snap_repo([snap_issue(2, "Second page")])
    fv = sp([{"field": None}, {"name": "Todo", "field": {"name": "Status"}}])
    c = {"number": 1, "repository": {"nameWithOwner": "tbhb-dev/alpha"}}
    item: Json = {"id": "PVTI_1", "content": c, "fieldValues": fv}
    return {"data": {"node": {"id": "PVT_WORK", "items": sp([item])}}}


def v2(q: str, _v: Json) -> Json:
    if "repository(" in q:
        return snap_repo([snap_issue(1, "Nested", more_comments=True)])
    raise RuntimeError


def del_handler(store: IssueSnapshotStore, ev: type[DeliveryEvent], q: str) -> Json:
    if "repository(" in q:
        store.deliver(ev("issue", "delete", "tbhb-dev/alpha#1"))
        return snap_repo([snap_issue(1, "Nested", more_comments=True)])
    return {"data": {"node": {"comments": sp([{"id": "IC_2", "body": "2"}])}}}


def _bad_repo(issues: object) -> Json:
    return {"data": {"repository": {"issues": issues}}}


_NESTED_WORK_ITEM: Json = {"id": "I1", "fieldValues": sp([], "C1")}

REFUSAL_CASES: list[tuple[Json, Json | None, str]] = [
    ({"errors": [1]}, None, "GraphQL error"),
    ({"data": None}, None, "missing data"),
    ({"data": {"repository": None}}, None, "restricted"),
    (_bad_repo(None), None, "missing connection"),
    (_bad_repo({"nodes": "x", "pageInfo": {}}), None, "invalid page"),
    (_bad_repo({"nodes": [], "pageInfo": {"hasNextPage": True}}), None, "pageInfo"),
    (snap_repo([None]), None, "restricted node"),
    (snap_repo([], cursor="C1"), None, "repeated cursor"),
    (snap_repo([{"id": 1}]), None, "invalid issue"),
    (
        snap_repo([snap_issue(1, "Blocked") | {"blockedBy": sp([{"number": 2}])}]),
        None,
        "restricted relation endpoint",
    ),
    (snap_repo([]), {"data": {"node": None}}, "restricted"),
    (snap_repo([]), {"data": {"node": {"items": sp([{"id": 1}])}}}, "invalid item"),
    (snap_repo([]), {"data": {"node": {"items": sp([_NESTED_WORK_ITEM])}}}, "nested"),
]
