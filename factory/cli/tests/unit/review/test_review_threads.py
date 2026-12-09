"""Tests for listing and changing pull request review threads."""

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from integration.review.test_review_doc import FakeApi

from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.review import review, review_threads
from tbhbdev.support.github import graphql as github_graphql

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pytest_mock import MockerFixture

REPO = "tbhb-dev/tbhbdev"
NUMBER = 7
THREAD = "PRRT_ab-c"
ROOT = 4632604042
REPLY = 4635463433
NODE = {"pullRequest": {"number": NUMBER, "repository": {"nameWithOwner": REPO}}}
WRONG_PR = {"pullRequest": NODE["pullRequest"] | {"number": 8}}
WRONG_REPO = {
    "pullRequest": NODE["pullRequest"] | {"repository": {"nameWithOwner": "o/r"}}
}
BAD_SELECTOR = "expected a PRRT_ thread ID or a positive review comment database ID"
WRONG_TARGET = f"thread {THREAD} is not on this pull request"
OPEN = {
    "id": THREAD,
    "path": "src/tool.py",
    "line": 12,
    "originalLine": 9,
    "isResolved": False,
    "comments": {"nodes": [{
        "fullDatabaseId": str(ROOT), "author": {"login": "agent"},
        "body": "Handle missing input.\r\nHere is how.",
    }]},
}  # fmt: skip
OUTDATED = OPEN | {
    "id": "PRRT_outdated",
    "line": None,
    "isResolved": True,
    "comments": {"nodes": [{"fullDatabaseId": None, "author": None, "body": ""}]},
}
NO_COMMENTS: list[review_threads.Comment] = []
FILE = OPEN | {
    "id": "PRRT_file", "line": None, "originalLine": None,
    "comments": {"nodes": NO_COMMENTS},
}  # fmt: skip


def page(
    *nodes: object, cursor: object = None, more: bool = False
) -> dict[str, object]:
    page_info = {"endCursor": cursor, "hasNextPage": more}
    connection = {"nodes": list(nodes), "pageInfo": page_info}
    return {"data": {"repository": {"pullRequest": {"reviewThreads": connection}}}}


def reply(**data: object) -> dict[str, object]:
    return {"data": data}


def setup_api(mocker: MockerFixture, *responses: object) -> FakeApi:
    api = FakeApi(*responses)
    mocker.patch.object(review, "GhApi", autospec=True, return_value=api)
    mocker.patch.object(
        pr_repository, "origin_repository", autospec=True, return_value=REPO
    )
    return api


def graphql_call(query: str, **variables: object) -> tuple[str, str, dict[str, object]]:
    return "POST", "graphql", {"query": query, "variables": variables}


def read_page(after: str | None = None) -> tuple[str, str, dict[str, object]]:
    return graphql_call(
        review_threads.THREADS, owner="tbhb-dev", repo="tbhbdev", pr=NUMBER, after=after
    )


def mutate(command: str) -> tuple[str, str, dict[str, object]]:
    query = (
        f"mutation($id: ID!) {{ {command}ReviewThread(input: {{threadId: $id}})"
        " { thread { id isResolved } } }"
    )
    return graphql_call(query, id=THREAD)


@pytest.mark.parametrize("unresolved", [False, True])
def test_threads_cli(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    *,
    unresolved: bool,
) -> None:
    api = setup_api(mocker, page(OPEN, cursor="next", more=True), page(OUTDATED, FILE))
    flags = ["--unresolved"] if unresolved else []
    assert review.main(["threads", "7", *flags], "review") == 0
    expected = f"{THREAD}\tsrc/tool.py:12\tunresolved\tagent\tHandle missing input.\n"
    if not unresolved:
        expected += "PRRT_outdated\tsrc/tool.py:9\tresolved\t-\t\n"
    expected += "PRRT_file\tsrc/tool.py:-\tunresolved\t-\t\n"
    assert capsys.readouterr() == (expected, "")
    assert api.calls == [read_page(), read_page("next")]


@pytest.mark.parametrize(
    ("command", "resolved"), [("resolve", True), ("unresolve", False)]
)
def test_set_thread_state(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    command: str,
    *,
    resolved: bool,
) -> None:
    operation = f"{command}ReviewThread"
    changed = reply(**{operation: {"thread": {"id": THREAD, "isResolved": resolved}}})
    api = setup_api(mocker, reply(node=NODE), changed)
    assert review.main([command, "7", THREAD], "review") == 0
    assert capsys.readouterr() == (f"{command}d {THREAD}\n", "")
    assert api.calls == [
        graphql_call(review_threads.THREAD_TARGET, id=THREAD),
        mutate(command),
    ]


@pytest.mark.parametrize(
    ("comment", "pages"),
    [({"id": ROOT}, [page(OPEN)]), ({"id": REPLY, "in_reply_to_id": ROOT},
        [page(OUTDATED, cursor="next", more=True), page(OPEN)]),
    ],
)  # fmt: skip
def test_resolve_by_comment_database_id(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    comment: dict[str, int],
    pages: list[dict[str, object]],
) -> None:
    changed = reply(resolveReviewThread={"thread": {"id": THREAD, "isResolved": True}})
    api = setup_api(mocker, comment, *pages, changed)
    comment_id = comment["id"]
    assert review.main(["resolve", "7", str(comment_id)], "review") == 0
    assert capsys.readouterr() == (f"resolved {THREAD}\n", "")
    assert api.calls[0] == ("GET", f"repos/{REPO}/pulls/comments/{comment_id}", None)
    assert api.calls[1:-1] == [read_page(), read_page("next")][: len(pages)]
    assert api.calls[-1] == mutate("resolve")


@pytest.mark.parametrize(
    ("selector", "responses", "message"),
    [
        ("0", [], BAD_SELECTOR),
        (THREAD, [{}], "GitHub returned no GraphQL data"),
        (THREAD, [reply(node=None)], WRONG_TARGET),
        (THREAD, [reply(node=WRONG_PR)], WRONG_TARGET),
        (THREAD, [reply(node=WRONG_REPO)], WRONG_TARGET),
        (str(ROOT), [{"id": REPLY}], f"GitHub did not return review comment {ROOT}"),
        (str(ROOT), [{"id": ROOT}, page(OUTDATED)],
         f"review comment {ROOT} has no thread on this pull request"),
    ],
)  # fmt: skip
def test_refusals_stop_before_mutation(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    selector: str,
    responses: list[object],
    message: str,
) -> None:
    api = setup_api(mocker, *responses)
    assert review.main(["resolve", "7", selector], "review") == 1
    assert capsys.readouterr() == ("", f"PR 7 resolve: {message}\n")
    assert len(api.calls) == len(responses)


@pytest.mark.parametrize(
    "bad_pages", [[reply(repository=None)], [page(more=True)],
        [page(cursor="next", more=True), page(cursor="next", more=True)]],
)  # fmt: skip
def test_invalid_thread_pages(bad_pages: list[object]) -> None:
    api = FakeApi(*bad_pages)
    with pytest.raises(
        review_threads.ReviewError,
        match=r"^GitHub returned no usable review thread page$",
    ):
        list(review_threads.list_rows(api, REPO, NUMBER, unresolved=False))


@pytest.mark.parametrize(
    "changed", [None, {"id": THREAD, "isResolved": False},
        {"id": "PRRT_other", "isResolved": True}, {"id": THREAD, "isResolved": 1}],
)  # fmt: skip
def test_mutation_must_confirm_the_requested_state(changed: object) -> None:
    api = FakeApi(reply(node=NODE), reply(resolveReviewThread={"thread": changed}))
    with pytest.raises(
        review_threads.ReviewError, match=f"did not confirm resolve for thread {THREAD}"
    ):
        review_threads.update(api, REPO, NUMBER, THREAD, "resolve")


class FakeRest:
    """Minimal REST transport returning queued responses."""

    def __init__(self, *responses: object) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str, dict[str, object] | None]] = []

    def request(
        self, method: str, path: str, payload: dict[str, object] | None = None
    ) -> object:
        self.calls.append((method, path, payload))
        return self._responses.pop(0)


def fake_gh(
    stdout: str, *, returncode: int = 0, stderr: str = ""
) -> tuple[list[list[str]], github_graphql.GhTransport]:
    """Build a fake gh transport that records argv."""
    calls: list[list[str]] = []

    def run(argv: Sequence[str]) -> github_graphql.GhResult:
        calls.append(list(argv))
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)

    return calls, run


def test_rest_transport_sends_query_and_returns_data() -> None:
    rest = FakeRest({"data": {"viewer": {"login": "octocat"}}})
    data = github_graphql.graphql(
        rest, "query($n: Int!) { viewer { login } }", n=1, owner="tbhb-dev"
    )
    assert data == {"viewer": {"login": "octocat"}}
    assert rest.calls == [
        (
            "POST",
            "graphql",
            {
                "query": "query($n: Int!) { viewer { login } }",
                "variables": {"n": 1, "owner": "tbhb-dev"},
            },
        )
    ]


def test_gh_transport_sends_query_and_variables() -> None:
    calls, run = fake_gh(json.dumps({"data": {"repository": {"name": "tbhbdev"}}}))
    data = github_graphql.graphql(
        run,
        "query($owner: String!, $number: Int!) { ok }",
        owner="tbhb-dev",
        number=12,
    )
    assert data == {"repository": {"name": "tbhbdev"}}
    assert calls == [[
        "api", "graphql", "-f", "query=query($owner: String!, $number: Int!) { ok }",
        "-f", "owner=tbhb-dev", "-F", "number=12",
    ]]  # fmt: skip


@pytest.mark.parametrize(
    "response",
    [
        {"errors": [{"message": "Resource not accessible"}]},
        {"data": {"viewer": None}, "errors": [{"message": "bad field"}]},
        {"errors": ["plain error"]},
        {"errors": "plain error"},
    ],
)
def test_errors_entry_raises_graphql_error_for_rest(response: object) -> None:
    rest = FakeRest(response)
    with pytest.raises(github_graphql.GraphQLError):
        github_graphql.graphql(rest, "query { viewer { login } }")


def test_errors_entry_raises_graphql_error_for_gh() -> None:
    _, run = fake_gh(json.dumps({"errors": [{"message": "not found"}]}))
    with pytest.raises(github_graphql.GraphQLError, match="not found"):
        github_graphql.graphql(run, "query { viewer { login } }")


def test_gh_nonzero_exit_raises_graphql_error() -> None:
    _, run = fake_gh("", returncode=1, stderr="queue\n  unavailable\n")
    with pytest.raises(github_graphql.GraphQLError, match=r"^queue unavailable$"):
        github_graphql.graphql(run, "query { viewer { login } }")


def test_gh_invalid_json_raises_graphql_error() -> None:
    _, run = fake_gh("<html>")
    with pytest.raises(github_graphql.GraphQLError, match="invalid JSON"):
        github_graphql.graphql(run, "query { viewer { login } }")


@pytest.mark.parametrize("response", [{}, {"data": None}, "not-a-dict"])
def test_missing_data_raises_graphql_error(response: object) -> None:
    rest = FakeRest(response)
    with pytest.raises(
        github_graphql.GraphQLError, match="GitHub returned no GraphQL data"
    ):
        github_graphql.graphql(rest, "query { viewer { login } }")
