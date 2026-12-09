"""A fake GitHub client and the GraphQL pages issue snapshot tests replay."""

from typing import TYPE_CHECKING
lazy from collections.abc import Callable

if TYPE_CHECKING:
    from tbhbdev.content_model import Json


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
