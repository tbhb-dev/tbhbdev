"""Tests for GitHub reads, the gh subprocess runner, and issue snapshots."""

import sqlite3
import subprocess
from contextlib import closing
from datetime import UTC, datetime
from typing import TYPE_CHECKING, override
from unittest.mock import Mock

import httpx2
import pytest
from unit.content import snapshot_cases as sc

from tbhbdev.content import issue_snapshot as snap
from tbhbdev.content_model import Refused
from tbhbdev.gh_app import shim as gh_shim
from tbhbdev.read import github
from tbhbdev.support import gh_command, github_rest

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbdev.content_model import Json

FAKE = "fake-read-value"  # Stub credential.
PATH = "/repos/o/r/pulls/7"
GH = "/fake/bin/gh"


@pytest.mark.parametrize("inherit", [True, False])
def test_gh_command_uses_the_selected_environment(
    monkeypatch: pytest.MonkeyPatch, inherit: bool
) -> None:
    monkeypatch.setenv("GH_CONFIG_DIR", "inherited")
    monkeypatch.setenv("GH_PROMPT_DISABLED", "0")
    env = None if inherit else {"GH_CONFIG_DIR": "selected"}
    argv = ["gh", "api", "example"]
    reply = subprocess.CompletedProcess(argv, 0, "reply", "")
    invoke = Mock(return_value=reply)
    monkeypatch.setattr(subprocess, "run", invoke)

    assert gh_command.run(argv, env=env, stdin="request") is reply
    assert invoke.call_args.args == (argv,)
    options = invoke.call_args.kwargs
    assert options["input"] == "request"
    assert options["text"] is True
    assert options["env"]["GH_CONFIG_DIR"] == ("inherited" if inherit else "selected")
    assert options["env"]["GH_PROMPT_DISABLED"] == "1"
    assert env == (None if inherit else {"GH_CONFIG_DIR": "selected"})


def test_gh_command_raises_one_error_with_the_exit_code_and_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    argv = ["/example/bin/gh", "pr", "view", "1"]
    reply = subprocess.CompletedProcess(argv, 4, b"reply\n", b"denied\n")
    invoke = Mock(return_value=reply)
    monkeypatch.setattr(subprocess, "run", invoke)

    with pytest.raises(gh_command.GHCommandError, match="exit 4") as error:
        gh_command.run(argv, stdin=b"")

    assert invoke.call_args.args == (argv,)
    assert invoke.call_args.kwargs["text"] is False
    assert error.value.returncode == 4
    assert error.value.stdout == b"reply\n"
    assert error.value.stderr == b"denied\n"


class Fake:
    """A `gh` that answers `auth token`, and a mock GitHub that counts requests."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.requests: list[httpx2.Request] = []
        self.order: list[str] = []
        self.commands: list[list[str]] = []
        self.reply = httpx2.Response(200, json={"ok": True})
        self.fail: Exception | None = None
        self.failure: Exception | None = None
        self.code, self.out = 0, f"{FAKE}\n"
        self.reserve = Mock(side_effect=self.reserved)
        self.real_gh = Mock(return_value=GH)
        self.root = Mock(return_value="root")
        self.real = github.build_client
        monkeypatch.setattr(gh_shim, "real_gh", self.real_gh)
        monkeypatch.setattr(gh_shim, "session_root", self.root)
        monkeypatch.setattr(gh_shim, "limits", Mock(return_value=(3, 4)))
        monkeypatch.setattr(gh_shim, "reserve", self.reserve)
        monkeypatch.setattr(subprocess, "run", self.run)
        monkeypatch.setattr(github, "build_client", self.build)

    def reserved(self, *_args: object) -> None:
        self.order.append("reserve")

    def run(
        self, command: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        if self.failure:
            raise self.failure
        return subprocess.CompletedProcess(command, self.code, self.out, self.out)

    def build(self, _token: str = FAKE) -> httpx2.Client:
        return self.real(FAKE, transport=httpx2.MockTransport(self.handle))

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        self.order.append("get")
        if self.fail:
            raise self.fail
        return self.reply


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Fake:
    return Fake(monkeypatch)


def test_one_get_with_headers(fake: Fake) -> None:
    assert github.get(PATH) == {"ok": True}
    (request,) = fake.requests
    assert (request.method, str(request.url)) == (
        "GET",
        f"https://api.github.com{PATH}",
    )
    assert request.headers["Accept"] == "application/vnd.github+json"
    assert request.headers["Authorization"] == f"Bearer {FAKE}"
    assert not request.content
    assert fake.commands == [[GH, "auth", "token", "--hostname", "github.com"]]


def test_refuses_other_methods_and_bodies(fake: Fake) -> None:
    with fake.build() as c:
        for send in (
            lambda: c.post(PATH, json={}),
            lambda: c.request("GET", PATH, content=b"x"),
            lambda: c.request("GET", PATH, content=iter([b"x"])),
        ):
            with pytest.raises(github.ToolError, match="GET"):
                send()
    assert fake.requests == []


@pytest.mark.parametrize(
    ("status", "text", "message"),
    [
        (401, FAKE, "401"),
        (403, FAKE, "403"),
        (500, FAKE, "500"),
        (301, FAKE, "301"),
        (200, "not json", "malformed"),
    ],
)
def test_tool_outcomes(fake: Fake, status: int, text: str, message: str) -> None:
    fake.reply = httpx2.Response(status, text=text)
    with pytest.raises(github.ToolError, match=message) as raised:
        github.get(PATH)
    assert FAKE not in str(raised.value)


def test_not_found(fake: Fake) -> None:
    fake.reply = httpx2.Response(404)
    with pytest.raises(github.NotFoundError):
        github.get(PATH)


def test_transport_error(fake: Fake) -> None:
    fake.fail = httpx2.ConnectError(f"cannot connect with {FAKE}")
    with pytest.raises(github.ToolError, match="network") as raised:
        github.get(PATH)
    assert FAKE not in str(raised.value)


def test_budget_reserved_once_before_the_request(fake: Fake) -> None:
    github.get(PATH)
    assert fake.order == ["reserve", "get"]
    ((gh, root, now, *limits),) = (c.args for c in fake.reserve.call_args_list)
    assert (gh, root, limits) == (GH, "root", [3, 4])
    assert isinstance(now, float)


def test_no_budget_outside_a_session(fake: Fake) -> None:
    fake.root.configure_mock(return_value=None)
    github.get(PATH)
    assert fake.order == ["get"]


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (gh_shim.RefusalError("over budget: 3 calls"), "over budget: 3 calls"),
        (OSError("no state"), "no state"),
    ],
)
def test_refusal_stops_the_request(fake: Fake, error: Exception, text: str) -> None:
    fake.reserve.configure_mock(side_effect=error)
    with pytest.raises(github.ToolError, match=text):
        github.get(PATH)
    assert fake.requests == []


@pytest.mark.parametrize("failure", [OSError(FAKE), subprocess.TimeoutExpired([GH], 1)])
def test_gh_cannot_run(fake: Fake, failure: Exception) -> None:
    fake.failure = failure
    check_setup(fake)


@pytest.mark.parametrize(("code", "out"), [(0, "\n"), (3, FAKE)])
def test_no_token(fake: Fake, code: int, out: str) -> None:
    fake.code, fake.out = code, out
    check_setup(fake)


def test_no_gh(fake: Fake) -> None:
    fake.real_gh.configure_mock(return_value=None)
    check_setup(fake)


def check_setup(fake: Fake) -> None:
    with pytest.raises(github.ToolError) as raised:
        github.get(PATH)
    message = str(raised.value)
    assert "no GitHub credential" in message
    assert "`tbhbdev gh-app` with `--permissions`" in message
    assert FAKE not in message
    assert fake.requests == []
    fake.reserve.assert_not_called()


NEXT_LINK = '<https://api.github.com/items?page={}>; rel="next"'


def serve_pages(pages: list[object]) -> tuple[httpx2.Client, list[httpx2.Request]]:
    """A client whose Nth request answers pages[N], linked to the one after."""
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        index = len(seen)
        links = {"Link": NEXT_LINK.format(index + 1)} if index < len(pages) else {}
        return httpx2.Response(200, json=pages[index - 1], headers=links)

    client = github_rest.client(
        github_rest.APP, FAKE, transport=httpx2.MockTransport(handler)
    )
    return client, seen


def test_client_has_the_shared_root_and_one_accept_header() -> None:
    client = github_rest.client(github_rest.APP, FAKE)
    assert str(client.base_url) == "https://api.github.com"
    assert client.headers.get_list("Accept") == ["application/vnd.github+json"]
    assert client.headers["Authorization"] == f"Bearer {FAKE}"
    assert client.trust_env is False


@pytest.mark.parametrize("kind", [github_rest.APP, github_rest.READ])
def test_call_kinds_do_not_follow_redirects(kind: github_rest.CallKind) -> None:
    client = github_rest.client(kind, FAKE)
    assert client.follow_redirects is False
    assert client.timeout == httpx2.Timeout(kind.timeout)


def test_call_kinds_differ_in_timeout() -> None:
    assert github_rest.APP.timeout != github_rest.READ.timeout


def test_paginate_returns_every_page_with_one_accept_header() -> None:
    client, seen = serve_pages([[1, 2], [3], [4, 5]])
    assert github_rest.paginate(client, "/items") == [1, 2, 3, 4, 5]
    assert len(seen) == 3
    assert seen[0].url.params["per_page"] == "100"
    assert all(
        request.headers.get_list("Accept") == ["application/vnd.github+json"]
        for request in seen
    )


def test_paginate_refuses_a_next_page_off_github() -> None:
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200, json=[1], headers={"Link": '<https://example.test/x>; rel="next"'}
        )

    client = github_rest.client(
        github_rest.APP, FAKE, transport=httpx2.MockTransport(handler)
    )
    with pytest.raises(ValueError, match="not on GitHub"):
        github_rest.paginate(client, "/items")


def test_paginate_refuses_a_page_that_is_not_a_list() -> None:
    client, _ = serve_pages([{"message": "no"}])
    with pytest.raises(TypeError, match="not a JSON list"):
        github_rest.paginate(client, "/items")


_SCOPE = snap.SnapshotScope("app-cred-1", ("tbhb-dev/alpha",))
_ADDRESSES = [f"tbhb-dev/alpha#{n}" for n in range(1, 6)]


def _bootstrap(path: Path, titles: list[str]) -> snap.IssueSnapshotStore:
    store = snap.IssueSnapshotStore(path, _SCOPE)
    issues: list[object] = [sc.snap_issue(n, t) for n, t in enumerate(titles, 1)]
    store.bootstrap(sc.SnapClient(lambda _q, _v: sc.snap_repo(issues)))
    return store


def test_v1_paging_during_an_edit_returns_the_pinned_rows(tmp_path: Path) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["a", "b", "c", "d", "e"])
    original = store.list_rows("issue")
    page1, cursor = store.page("issue", "alice", limit=2)
    assert cursor is not None
    assert cursor.startswith("snap:")
    repeated_page, _ = store.page("issue", "alice", limit=2)
    assert repeated_page == page1

    _bootstrap(tmp_path / "s.sqlite3", ["a", "EDITED", "c", "d", "e", "f"])
    assert len(store.list_rows("issue")) == 6

    rows = list(page1)
    while cursor is not None:
        page, cursor = store.page("issue", "alice", limit=2, cursor=cursor)
        rows.extend(page)
    assert rows == original
    assert [r["address"] for r in rows] == _ADDRESSES


def test_v2_token_is_refused_for_another_reader_or_query(tmp_path: Path) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["a", "b", "c"])
    _, cursor = store.page("issue", "alice", limit=1)
    assert cursor is not None
    with pytest.raises(Refused, match="another reader"):
        store.page("issue", "bob", limit=1, cursor=cursor)
    with pytest.raises(Refused, match="another query"):
        store.page("repository", "alice", limit=1, cursor=cursor)
    with pytest.raises(Refused, match="another query"):
        store.page("issue", "alice", limit=2, cursor=cursor)


def test_unknown_snapshot_and_malformed_cursors_are_refused(tmp_path: Path) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["a", "b", "c"])
    _, cursor = store.page("issue", "alice", limit=1)
    assert cursor is not None
    _, sid, query, who, offset = cursor.split(":")
    forged = f"snap:{'0' * 16}:{query}:{who}:{offset}"
    with pytest.raises(Refused, match="unknown snapshot"):
        store.page("issue", "alice", limit=1, cursor=forged)
    bad_cursors = (
        "",
        "page:1",
        f"other:{sid}:{query}:{who}:1",
        f"snap:{sid}:{query}:{who}:x",
    )
    for bad in bad_cursors:
        with pytest.raises(Refused, match="invalid snapshot cursor"):
            store.page("issue", "alice", limit=1, cursor=bad)


def test_page_refuses_without_a_published_snapshot_or_a_positive_limit(
    tmp_path: Path,
) -> None:
    store = snap.IssueSnapshotStore(tmp_path / "s.sqlite3", _SCOPE)
    with pytest.raises(Refused, match="no snapshot published"):
        store.page("issue", "alice", limit=1)
    with pytest.raises(Refused, match="limit"):
        store.page("issue", "alice", limit=0)


def _age(path: Path, seconds: int) -> None:
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "UPDATE snapshot_meta SET published_at = datetime('now', ?) || '+00:00'",
            (f"-{seconds} seconds",),
        )


def test_v1_offline_returns_the_last_snapshot_with_its_age(tmp_path: Path) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["a", "b"])
    _age(tmp_path / "s.sqlite3", 90)
    result = store.run_snapshot(offline=True)
    assert [r["address"] for r in result.rows["issue"]] == _ADDRESSES[:2]
    assert 90 <= result.age_seconds < 120


def test_fresh_requires_an_authorized_client_and_resets_the_age(
    tmp_path: Path,
) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["a"])
    _age(tmp_path / "s.sqlite3", 90)
    with pytest.raises(Refused, match="authorized"):
        store.run_snapshot()
    client = sc.SnapClient(lambda _q, _v: sc.snap_repo([sc.snap_issue(1, "new")]))
    result = store.run_snapshot(client)
    assert result.rows["issue"][0]["title"] == "new"
    assert result.age_seconds < 60


def test_offline_without_a_snapshot_is_refused(tmp_path: Path) -> None:
    store = snap.IssueSnapshotStore(tmp_path / "s.sqlite3", _SCOPE)
    with pytest.raises(Refused, match="no snapshot published"):
        store.run_snapshot(offline=True)


def test_v2_revoked_credential_is_refused_offline_and_fresh(tmp_path: Path) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["a", "b", "c"])
    _, cursor = store.page("issue", "alice", limit=1)
    assert cursor is not None
    store.revoke_credential()
    with pytest.raises(Refused, match="credential revoked"):
        store.run_snapshot(offline=True)
    with pytest.raises(Refused, match="credential revoked"):
        store.list_rows("issue")
    with pytest.raises(Refused, match="credential revoked"):
        store.page("issue", "alice", limit=1, cursor=cursor)
    client = sc.SnapClient(lambda _q, _v: sc.snap_repo([sc.snap_issue(1, "x")]))
    with pytest.raises(Refused, match="credential revoked"):
        store.run_snapshot(client)
    reopened = snap.IssueSnapshotStore(tmp_path / "s.sqlite3", _SCOPE)
    with pytest.raises(Refused, match="credential revoked"):
        reopened.run_snapshot(offline=True)


def test_bootstrap_requests_and_stores_issue_type(tmp_path: Path) -> None:
    queries: list[str] = []

    def handler(q: str, _v: object) -> dict[str, object]:
        queries.append(q)
        return sc.snap_repo(
            [sc.snap_issue(1, "Typed", issue_type="Task"), sc.snap_issue(2, "Untyped")]
        )

    store = snap.IssueSnapshotStore(tmp_path / "s.sqlite3", _SCOPE)
    store.bootstrap(sc.SnapClient(handler))
    assert any("issueType { name }" in q for q in queries)
    rows = store.list_rows("issue")
    assert [r["type"] for r in rows] == ["Task", None]


def test_graph_links_are_hydrated_across_nested_pages(tmp_path: Path) -> None:
    def link(num: int) -> dict[str, object]:
        return {"number": num, "repository": {"nameWithOwner": "tbhb-dev/Alpha"}}

    issue = sc.snap_issue(1, "a") | {
        "parent": link(9),
        "subIssues": sc.sp([link(3)]),
        "blockedBy": sc.sp([link(5)], "B1"),
    }

    def respond(query: str, _vars: dict[str, object]) -> dict[str, object]:
        if "repository(" in query:
            return sc.snap_repo([issue])
        return {"data": {"node": {"blockedBy": sc.sp([link(4)])}}}

    store = snap.IssueSnapshotStore(tmp_path / "s.sqlite3", _SCOPE)
    store.bootstrap(sc.SnapClient(respond))
    graph = store.list_rows("issue")[0]["graph"]
    assert graph == {
        "parent": "tbhb-dev/alpha#9",
        "sub_issues": ["tbhb-dev/alpha#3"],
        "blocked_by": ["tbhb-dev/alpha#4", "tbhb-dev/alpha#5"],
        "blocking": [],
        "relates_to": [],
    }


class RefreshClient(sc.SnapClient):
    remaining = 5000

    @override
    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        assert (method, path, payload) == ("GET", "/rate_limit", None)
        return {"resources": {"graphql": {"remaining": self.remaining}}}


def _event(seq: int, delivery: str, kind: str) -> Json:
    return {
        "seq": seq,
        "provider": "github",
        "delivery": delivery,
        "event": kind,
        "received_at": datetime.now(UTC).isoformat(),
        "payload": {"title": "Old"},
    }


def test_event_refresh_matches_full_read_after_a_gap_and_work_removal(
    tmp_path: Path,
) -> None:
    parent, child = sc.snap_issue(1, "Old"), sc.snap_issue(2, "Child")
    items: list[object] = [{"id": "ITEM", "content": child, "fieldValues": sc.sp([])}]
    repo = {"nameWithOwner": "tbhb-dev/alpha"}

    def read(query: str, _variables: Json) -> Json:
        data: Json = {"rateLimit": {"remaining": 4990}, "node": {"items": sc.sp(items)}}
        if "repository(" in query:
            data["repository"] = {"issues": sc.sp([parent, child])}
        return {"data": data}

    api = RefreshClient(read)
    store = snap.IssueSnapshotStore(tmp_path / "events.db", _SCOPE)
    pages: dict[int, Json] = {}

    def events(after: int) -> Json:
        return pages.get(after, {"last_seq": after, "events": []})

    store.refresh_events(api, events, work_project="WORK")
    assert len(store.list_rows("work_item")) == 1
    parent.update(title="Current", subIssues=sc.sp([{"number": 2, "repository": repo}]))
    child["parent"] = {"number": 1, "repository": repo}
    items.clear()
    pages[0] = {
        "last_seq": 5,
        "gap": {"from": 1, "to": 2},
        "events": [
            _event(3, "new", "projects_v2_item"),
            _event(4, "old", "sub_issues"),
            _event(5, "new", "projects_v2_item"),
        ],
    }
    store.refresh_events(api, events, work_project="WORK")
    full = snap.IssueSnapshotStore(tmp_path / "full.db", _SCOPE)
    full.bootstrap(api, work_project="WORK")
    assert store.run_snapshot(offline=True).rows == full.run_snapshot(offline=True).rows
    assert len(store.list_rows("issue")) == 2
    assert store.list_rows("work_item") == []
    pages[5] = {
        "last_seq": 7,
        "events": [_event(6, "old", "sub_issues"), _event(7, "ignored", "push")],
    }
    budget_check = RefreshClient(Mock(side_effect=AssertionError))
    store.refresh_events(budget_check, events, work_project="WORK")
    stale = _event(8, "old", "sub_issues") | {"received_at": "2000-01-01T00:00:00Z"}
    pages[7] = {"last_seq": 8, "events": [stale]}
    with pytest.raises(AssertionError):
        store.refresh_events(budget_check, events, work_project="WORK")
    store.refresh_events(api, events, work_project="WORK")
    with closing(sqlite3.connect(store.db_path)) as conn, conn:
        conn.execute("UPDATE snapshot_event_position SET compared_on = '2000-01-01'")
    parent["title"] = "Nightly edit"
    store.refresh_events(api, events, work_project="WORK")
    assert store.list_rows("issue")[0]["title"] == "Nightly edit"

    invalid_pages: list[tuple[Json, str]] = [
        ({}, "invalid event gateway page"),
        (
            {"last_seq": 9, "events": [_event(10, "update", "issues")]},
            "invalid event gateway sequence",
        ),
        ({"last_seq": 9, "events": []}, "cursor does not match"),
    ]
    for page, problem in invalid_pages:
        pages[8] = page
        with pytest.raises(Refused, match=problem):
            store.refresh_events(budget_check, events, work_project="WORK")


@pytest.mark.parametrize(
    ("problem", "calls"),
    [
        ("reserve", 1),
        ("after one retry", 4),
        ("request failed", 2),
        ("quota unavailable", 2),
    ],
)
def test_failed_refresh_keeps_rows_and_cursor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str, calls: int
) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["Old"])
    sleep = Mock()
    monkeypatch.setattr(snap, "sleep", sleep)

    def fail(_query: str, _variables: Json) -> Json:
        if problem == "reserve":
            api.remaining = 1
        if problem == "quota unavailable":
            return {}
        msg = "request failed" if problem == "request failed" else "HTTP 429"
        raise subprocess.SubprocessError(msg)

    read = Mock(side_effect=fail)
    api = RefreshClient(read)
    pages: dict[int, Json] = {
        0: {"last_seq": 2, "events": [_event(2, "update", "issues")]},
        2: {"last_seq": 2, "events": []},
    }
    events = Mock(side_effect=pages.__getitem__)
    for _ in range(2):
        with pytest.raises(Refused, match=problem):
            store.refresh_events(api, events)
    assert read.call_count == calls
    assert sleep.call_count == (2 if problem == "after one retry" else 0)
    assert [call.args[0] for call in events.call_args_list] == [0, 2, 0, 2]
    assert store.list_rows("issue")[0]["title"] == "Old"
