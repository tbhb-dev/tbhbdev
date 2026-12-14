"""Responses for issue creation recovery tests."""

import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tbhbdev.support.json import Json

RECOVERY_CASES = [
    ("found", ""),
    ("rejected", ""),
    ("empty", "keep the request"),
    ("post-error", "keep the request"),
    ("invalid-post", "keep the request"),
    ("conflict", "conflicting issue"),
    ("pr", "conflicting issue"),
    ("duplicate", "duplicate markers"),
    ("partial", "incomplete issue"),
    ("null-node", "incomplete issue"),
    ("query-error", "could not read all issues"),
    ("repository", "could not read all issues"),
    ("missing-page", "could not read all issues"),
    ("repeated-cursor", "could not read all issues"),
    ("verify-error", "could not read the matched issue"),
]

REPO = "example/demo"
CREATED: Json = {"number": 7, "node_id": "ISSUE"}
SCAN_PAGES = 2


def _page(nodes: list[object], *, next_page: bool = False) -> Json:
    issues = {
        "nodes": nodes,
        "pageInfo": {"hasNextPage": next_page, "endCursor": "next"},
    }
    return {"data": {"repository": {"nameWithOwner": REPO, "issues": issues}}}


class RecoveryClient:
    def __init__(self, case: str) -> None:
        self.case = case
        self.posts: list[Json] = []
        self.cursors: list[object] = []
        self.marker_body = ""

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if (method, path) == ("GET", f"/repos/{REPO}"):
            return {"full_name": REPO, "visibility": "private"}
        if method == "GET":
            assert path == f"/repos/{REPO}/issues/7"
            if self.case == "verify-error":
                raise TimeoutError
            return {
                **CREATED,
                "body": self.marker_body,
                **{"conflict": {"node_id": "OTHER"}, "pr": {"pull_request": {}}}.get(
                    self.case, {}
                ),
            }
        assert (method, path) == ("POST", f"/repos/{REPO}/issues")
        assert payload is not None
        self.posts.append(payload)
        if len(self.posts) > 1:
            return dict(CREATED)
        self.marker_body = str(payload["body"])
        if self.case == "invalid-post":
            return {"number": 0}
        if self.case in {"rejected", "post-error"}:
            stderr = (
                "gh: Validation Failed (HTTP 422)\n" if self.case == "rejected" else ""
            )
            raise subprocess.CalledProcessError(1, "gh", stderr=stderr)
        raise TimeoutError

    def graphql(self, query: str, variables: Json) -> Json:
        assert "states: [OPEN, CLOSED]" in query
        assert (variables["owner"], variables["name"]) == ("example", "demo")
        self.cursors.append(variables["cursor"])
        candidate = {**CREATED, "body": self.marker_body}
        if len(self.cursors) == 1:
            return _page(
                [{**candidate, "body": f"{self.marker_body} suffix"}], next_page=True
            )
        assert len(self.cursors) == SCAN_PAGES
        if self.case == "query-error":
            raise TimeoutError
        if self.case in {"empty", "rejected", "post-error", "invalid-post"}:
            return _page([])
        pages: dict[str, Json] = {
            "duplicate": _page([candidate, {**candidate, "number": 8}]),
            "partial": _page([candidate, {}]),
            "null-node": _page([None]),
            "repository": {"data": {}},
            "missing-page": {
                "data": {"repository": {"nameWithOwner": REPO, "issues": {}}}
            },
            "repeated-cursor": _page([], next_page=True),
        }
        return pages.get(self.case, _page([candidate]))
