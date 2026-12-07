"""Verify the writes and directions returned for issue links."""

from unittest.mock import Mock, call

import pytest

from tbhbdev.content import issue_link_edges as links

ISSUE = links.IssueRef("example", "project", 7)
TARGET = links.IssueRef("example", "project", 9)
OTHER_PR = links.IssueRef("example", "project", 10)
REPO = "/repos/example/project"
VISIBILITY = {"visibility": "private", "full_name": "example/project"}
ISSUE_DATA: links.Json = {"id": 70, "body": "Description\n", "type": {"name": "Task"}}
TARGET_DATA = {
    "id": 90,
    "url": TARGET.path,
    "type": {"name": "Feature"},
}


@pytest.fixture
def issue_and_client() -> tuple[links.Json, Mock]:
    issue = ISSUE_DATA.copy()
    blockers: list[links.Json] = []
    reads = {
        ISSUE.path: issue,
        TARGET.path: TARGET_DATA,
        REPO: VISIBILITY,
        TARGET.path + "/dependencies/blocked_by?per_page=100": blockers,
        REPO + "/pulls/9": {"state": "closed", "merged": False},
        REPO + "/pulls/10": {"state": "closed", "merged": True},
    }

    def rest(method: str, path: str, payload: links.Json | None = None) -> object:
        if method == "PATCH":
            assert path == ISSUE.path
            assert payload is not None
            issue.update(payload)
        if method == "GET":
            return reads[path]
        return issue

    api = Mock()
    api.rest.side_effect = rest
    return issue, api


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize(
    ("kind", "reverse", "add_call", "remove_call"),
    [
        (
            "parent",
            "sub-issue",
            call("POST", TARGET.path + "/sub_issues", {"sub_issue_id": 70}),
            call("DELETE", TARGET.path + "/sub_issue", {"sub_issue_id": 70}),
        ),
        (
            "blocked-by",
            "blocking",
            call("POST", ISSUE.path + "/dependencies/blocked_by", {"issue_id": 90}),
            call("DELETE", ISSUE.path + "/dependencies/blocked_by/90"),
        ),
        ("duplicate-of", "duplicated-by", None, None),
    ],
)
def test_set_and_remove_edges(
    kind: links.EdgeKind,
    reverse: str,
    add_call: object,
    remove_call: object,
    issue_and_client: tuple[links.Json, Mock],
) -> None:
    issue, api = issue_and_client
    options = links.WriteOptions(client=api)
    for remove, expected in ((False, add_call), (True, remove_call)):
        result = links.write_edge(ISSUE, TARGET, kind, options=options, remove=remove)
        assert result.forward == links.Edge(ISSUE, kind, TARGET)
        assert result.reverse == links.Edge(TARGET, reverse, ISSUE)
        if expected is None:
            assert (TARGET.issue_id in str(issue["body"])) is (not remove)
        else:
            assert api.rest.call_args == expected


@pytest.mark.usefixtures("private_issue_scans")
def test_only_merged_pull_requests_satisfy_prerequisites(
    issue_and_client: tuple[links.Json, Mock],
) -> None:
    issue, api = issue_and_client
    options = links.WriteOptions(client=api)
    related = "Description\n\n## Related\n\n- example/project#9\n"
    issue["body"] = related
    for pr, expected in ((TARGET, False), (OTHER_PR, True)):
        result = links.write_edge(ISSUE, pr, "prerequisite", options=options)
        assert result.satisfied is expected
        assert result.forward == links.Edge(ISSUE, "prerequisite", pr)
        assert result.reverse == links.Edge(pr, "prerequisite-for", ISSUE)
    assert str(issue["body"]).startswith(related)
    _, record = links.split_issue_record(str(issue["body"]))
    assert record == {"prerequisites": [TARGET.issue_id, OTHER_PR.issue_id]}

    removed = links.write_edge(
        ISSUE, TARGET, "prerequisite", options=options, remove=True
    )
    assert removed.forward == links.Edge(ISSUE, "prerequisite", TARGET)
    assert removed.reverse == links.Edge(TARGET, "prerequisite-for", ISSUE)
    _, record = links.split_issue_record(str(issue["body"]))
    assert record == {"prerequisites": [OTHER_PR.issue_id]}
