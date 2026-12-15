import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock, call

import pytest

from tbhbdev import cli
from tbhbdev.content import issue_client, issues
from tbhbdev.content.issue import link_checks as checks
from tbhbdev.content.model import Refused
from tbhbdev.pull_request import relationship
from tbhbdev.testing.fakes.native_status import status_reply
lazy from tbhbdev.support.json import Json


def test_live_issue_reads(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = Path(__file__).with_name("testdata") / "issue_reads.json"
    fixture = json.loads(path.read_text(encoding="utf-8"))
    replies: dict[str, dict[str, object]] = fixture["replies"]
    cases: list[
        tuple[list[str], str, int, object, str, list[tuple[str, str, object]]]
    ] = fixture["cases"]

    def graphql(_client: object, query: str, variables: object) -> dict[str, object]:
        field, reply, expected = next(responses)
        assert field in query
        assert expected is None or variables == expected
        if reply == "unavailable":
            raise OSError
        return replies[reply]

    monkeypatch.setattr("tbhbdev.content.issue_client.GitHubClient.graphql", graphql)
    for argv, repo, status, stdout, stderr, requests in cases:

        def gh(_argv: list[str], repo: str = repo) -> SimpleNamespace:
            return SimpleNamespace(returncode=0, stdout=repo)

        monkeypatch.setattr("tbhbdev.support.tools.gh", gh)
        responses = iter(requests)
        assert cli.main(["issue", *argv]) == status, argv
        output = capsys.readouterr()
        actual = json.loads(output.out) if isinstance(stdout, dict) else output.out
        assert (actual, output.err) == (stdout, stderr), argv
        assert next(responses, None) is None, argv


def test_issue_inventory_finishes_with_one_request_per_repository(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = Path(__file__).with_name("testdata") / "issue_reads.json"
    replies = json.loads(path.read_text(encoding="utf-8"))["replies"]
    empty = replies["empty connection"]["data"]["node"]["page"]
    repositories = iter(
        [
            (
                "demo",
                "first issue only",
                replies["first issue fields"]["data"]["node"]["page"],
            ),
            ("other", "other repository", empty),
        ]
    )

    def graphql(_client: object, query: str, variables: dict[str, object]) -> object:
        assert "page: issues(" in query, "inventory exceeded its request budget"
        name, reply, fields = next(repositories)
        assert variables == {"owner": "octo", "name": name, "cursor": None}
        page = replies[reply]["data"]["repository"]["page"]
        nested = {
            "issueFieldValues": fields,
            "labels": empty,
            "comments": empty,
            "subIssues": empty,
            "blockedBy": empty,
            "blocking": empty,
            "relatesTo": empty,
        }
        for row in page["nodes"]:
            row.update(
                {
                    field: value
                    for field, value in nested.items()
                    if f"{field}(" in query
                }
            )
            if "parent {" in query:
                row["parent"] = (
                    {"number": 7, "repository": {"nameWithOwner": "octo/other"}}
                    if row["number"] == 8
                    else None
                )
        return replies[reply]

    monkeypatch.setattr("tbhbdev.content.issue_client.GitHubClient.graphql", graphql)
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    args = [
        "issue",
        "list",
        "--repo",
        "octo/demo",
        "--repo",
        "octo/other",
        "--include",
        "relations",
    ]
    status = cli.main([*args, "--fresh", "--json"])
    assert next(repositories, None) is None
    result = json.loads(capsys.readouterr().out)
    first, second = result["issues"]
    assert first["id"] == "00000000-0000-4000-8000-000000000001"
    assert first["relations"]["parent"] == "octo/other#7"
    assert second["address"] == "octo/other#7"
    assert second["id"] is None
    assert (status, result["complete"]) == (2, False)


def test_issue_list_uses_cached_parent_without_extra_fetch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = Path(__file__).with_name("testdata") / "issue_reads.json"
    replies = json.loads(path.read_text(encoding="utf-8"))["replies"]
    empty = replies["empty connection"]["data"]["node"]["page"]
    page = replies["first issue only"]["data"]["repository"]["page"]
    issue = page["nodes"][0]
    issue.update(
        {
            "issueFieldValues": replies["first issue fields"]["data"]["node"]["page"],
            "labels": empty,
            "subIssues": empty,
            "blockedBy": empty,
            "blocking": empty,
            "relatesTo": empty,
            "parent": {"number": 7, "repository": {"nameWithOwner": "octo/other"}},
        }
    )
    queries_seen: list[str] = []

    def graphql(_client: object, query: str, variables: dict[str, object]) -> object:
        queries_seen.append(query)
        assert "page: issues(" in query
        assert "parent {" in query
        assert variables == {"owner": "octo", "name": "demo", "cursor": None}
        return {"data": {"repository": {"page": page}}}

    monkeypatch.setattr("tbhbdev.content.issue_client.GitHubClient.graphql", graphql)
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    status = cli.main(
        [
            "issue",
            "list",
            "--repo",
            "octo/demo",
            "--include",
            "relations",
            "--fresh",
            "--json",
        ]
    )
    result = json.loads(capsys.readouterr().out)
    assert (status, result["complete"], len(queries_seen)) == (0, True, 1)
    assert result["issues"][0]["relations"]["parent"] == "octo/other#7"


_CREATE_REPO = "tbhb-dev/tbhbdev"
_CREATE_REQUEST = "12345678-1234-4234-8234-123456789abc"
_CREATE_CLIENT = "tbhbdev.pull_request.issue_creation.GitHubClient"


@pytest.fixture
def create_args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.delenv("TBHBDEV_RUN_LOG", raising=False)
    monkeypatch.delenv("TBHBDEV_RUN_STAMP_DIR", raising=False)
    body = tmp_path / "body.md"
    body.write_text("criteria:\n- Reports reach readers\n", encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr("tbhbdev.content.issues._scan", Mock())
    return [
        "issue",
        "create",
        f"--repo={_CREATE_REPO}",
        "--type=Chore",
        "--title=Send reports to readers",
        "--body-file",
        str(body),
        "--label=reports",
        "--label=delivery",
    ]


def test_create_refuses_a_type_that_uses_a_separate_app(
    create_args: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    flags = ["--type", "Incident"]
    client = Mock()
    monkeypatch.setattr(_CREATE_CLIENT, client)

    assert (
        cli.main([*create_args, *flags, "--request-id", _CREATE_REQUEST, "--json"]) == 1
    )
    client.assert_not_called()
    captured = capsys.readouterr()
    receipt = json.loads(captured.out)
    assert receipt["request_id"] == _CREATE_REQUEST
    assert receipt["issue_id"] is None
    assert receipt["pending_steps"][0] == "create_issue"
    assert "separate app" in captured.err


@pytest.mark.parametrize(
    ("flags", "error"),
    [
        (["--repo", "example/demo", "--json"], "require --repo"),
        (["--request-id", "12345678-1234-1234-8234-123456789abc"], "UUID v4 or v7"),
    ],
)
def test_create_rejects_invalid_flags(
    create_args: list[str],
    flags: list[str],
    error: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit, match=r"^2$"):
        cli.main([*create_args, *flags])
    assert error in capsys.readouterr().err


def test_create_reports_github_command_failure(
    create_args: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = Mock()
    client.rest.side_effect = subprocess.CalledProcessError(3, "gh", stderr="denied\n")
    monkeypatch.setattr(_CREATE_CLIENT, Mock(return_value=client))
    assert cli.main(create_args) == 3
    assert capsys.readouterr() == ("", "denied\n")


LINK_ISSUE = "/repos/example/demo/issues/7"
LINK_TARGET = "/repos/example/other/issues/9"


@pytest.fixture
def link_api(monkeypatch: pytest.MonkeyPatch) -> Mock:
    replies: dict[str, object] = {
        LINK_ISSUE: {"id": 456, "node_id": "DUP"},
        LINK_TARGET: {"id": 123, "node_id": "CANONICAL", "url": LINK_TARGET},
        f"{LINK_TARGET}/dependencies/blocked_by?per_page=100": list[object](),
        "/repos/example/demo": {"full_name": "example/demo", "visibility": "public"},
        "/repos/example/other": {"full_name": "example/other", "visibility": "public"},
    }

    def rest(method: str, path: str, *_payload: object) -> object:
        return replies[path] if method == "GET" else dict[str, object]()

    api = Mock()
    api.rest.side_effect = rest
    monkeypatch.setattr(issues, "GitHubClient", lambda: api)
    monkeypatch.setattr("tbhbdev.content.issues._audit", Mock())
    monkeypatch.setattr("tbhbdev.content.issue.relationships.audit", Mock())
    return api


@pytest.mark.parametrize(
    ("flag", "directions", "write"),
    [
        (
            "--parent",
            ("parent", "sub_issue"),
            call("POST", f"{LINK_TARGET}/sub_issues", {"sub_issue_id": 456}),
        ),
        (
            "--blocked-by",
            ("blocked_by", "blocks"),
            call("POST", f"{LINK_ISSUE}/dependencies/blocked_by", {"issue_id": 123}),
        ),
    ],
)
def test_link_reports_the_written_edge(
    flag: str,
    directions: tuple[str, str],
    write: object,
    link_api: Mock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["issue", "link", "example/demo#7", flag, "example/other#9"]) == 0
    assert link_api.rest.call_args == write
    forward, reverse = directions
    result = json.loads(capsys.readouterr().out)
    assert result.pop("receipt")["status"] == "completed"
    assert result == {
        "issue": "example/demo#7",
        "target": "example/other#9",
        "forward": forward,
        "reverse": reverse,
    }


def test_link_writes_every_repeated_blocker(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write = Mock(return_value=None)
    monkeypatch.setitem(relationship.RELATIONSHIP_WRITES, "block", write)
    blockers = ["example/other#9", "example/other#11"]
    argv = ["issue", "link", "example/demo#7", *(f"--blocked-by={b}" for b in blockers)]
    assert cli.main(argv) == 0
    assert [c.args[1].issue_id for c in write.call_args_list] == blockers
    lines = capsys.readouterr().out.splitlines()
    assert [json.loads(line)["target"] for line in lines] == blockers


@pytest.mark.parametrize("remove", [False, True])
def test_link_duplicate_reports_the_written_edge(
    remove: bool, link_api: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    status = "In review"
    calls: list[tuple[str, Json]] = []

    def graphql(query: str, variables: Json) -> Json:
        nonlocal status
        if (reply := status_reply(query, status)) is not None:
            return reply
        if "duplicateOf {" in query:
            node = {"state": "OPEN", "duplicateOf": {"id": "CANONICAL"}}
            return {"data": {"node": node}}
        if "setIssueStatus(" in query:
            status = "Done"
            return {}
        calls.append((query, variables))
        return {"data": {"unmarkIssueAsDuplicate": {"duplicate": {"state": "OPEN"}}}}

    link_api.graphql.side_effect = graphql
    argv = ["issue", "link", "example/demo#7", "--duplicate-of", "example/other#9"]
    assert cli.main([*argv, *(["--remove"] if remove else [])]) == 0
    query, variables = calls[-1]
    if remove:
        assert "unmarkIssueAsDuplicate" in query
        assert variables == {
            "input": {"duplicateId": "DUP", "canonicalId": "CANONICAL"}
        }
    else:
        assert "closeIssue" in query
        assert variables == {
            "input": {
                "issueId": "DUP",
                "duplicateIssueId": "CANONICAL",
                "stateReason": "DUPLICATE",
            }
        }
        assert status == "Done"
    assert json.loads(capsys.readouterr().out) == {
        "issue": "example/demo#7",
        "target": "example/other#9",
        "forward": "duplicate_of",
        "reverse": "duplicates",
    }


@pytest.mark.parametrize("unmark_state", ["CLOSED", "OPEN"])
def test_remove_duplicate_restores_done_issue_to_backlog(
    unmark_state: str, link_api: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    status = "Done"
    calls: list[tuple[str, Json]] = []
    status_writes: list[Json] = []

    def graphql(query: str, variables: Json) -> Json:
        nonlocal status
        if (reply := status_reply(query, status)) is not None:
            return reply
        if "duplicateOf {" in query:
            node = {"state": unmark_state, "duplicateOf": {"id": "CANONICAL"}}
            return {"data": {"node": node}}
        if "setIssueStatus(" in query:
            assert variables == {"issue": "DUP", "status": "PS_Backlog"}
            status = "Backlog"
            status_writes.append(variables)
            return {}
        calls.append((query, variables))
        if "unmarkIssueAsDuplicate(" in query:
            duplicate = {"state": unmark_state}
            return {"data": {"unmarkIssueAsDuplicate": {"duplicate": duplicate}}}
        assert "reopenIssue(" in query
        return {"data": {"reopenIssue": {"issue": {"state": "OPEN"}}}}

    link_api.graphql.side_effect = graphql
    argv = [
        "issue",
        "link",
        "example/demo#7",
        "--duplicate-of",
        "example/other#9",
        "--remove",
    ]
    assert cli.main(argv) == 0
    assert status == "Backlog"
    assert status_writes == [{"issue": "DUP", "status": "PS_Backlog"}]
    unmark_input: Json = {"duplicateId": "DUP", "canonicalId": "CANONICAL"}
    expected_calls: list[tuple[str, Json]] = [("unmarkIssueAsDuplicate", unmark_input)]
    if unmark_state == "CLOSED":
        expected_calls.append(("reopenIssue", {"issueId": "DUP"}))
    assert len(calls) == len(expected_calls)
    for (query, sent), (mutation, payload) in zip(calls, expected_calls, strict=True):
        assert mutation in query
        assert sent == {"input": payload}
    assert json.loads(capsys.readouterr().out)["forward"] == "duplicate_of"


def test_remove_duplicate_retries_backlog_after_reopen(
    link_api: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    state, canonical, status, fail_status = "CLOSED", "CANONICAL", "Done", True
    mutations: list[str] = []

    def graphql(query: str, _variables: Json) -> Json:
        nonlocal state, canonical, status
        if (reply := status_reply(query, status)) is not None:
            return reply
        if "duplicateOf {" in query:
            dup = {"id": canonical} if canonical else None
            return {"data": {"node": {"state": state, "duplicateOf": dup}}}
        if "unmarkIssueAsDuplicate(" in query:
            mutations.append("unmark")
            if canonical != "CANONICAL":
                msg = "GitHub GraphQL write failed"
                raise RuntimeError(msg)
            canonical = ""
            return {"data": {"unmarkIssueAsDuplicate": {"duplicate": {"state": state}}}}
        if "reopenIssue(" in query:
            mutations.append("reopen")
            state = "OPEN"
            return {"data": {"reopenIssue": {"issue": {"state": state}}}}
        mutations.append("status")
        if fail_status:
            msg = "GitHub GraphQL write failed"
            raise RuntimeError(msg)
        status = "Backlog"
        return {}

    link_api.graphql.side_effect = graphql
    argv = [
        "issue",
        "link",
        "example/demo#7",
        "--duplicate-of",
        "example/other#9",
        "--remove",
    ]
    assert cli.main(argv) == 1
    assert (state, canonical, status, mutations) == (
        "OPEN",
        "",
        "Done",
        ["unmark", "reopen", "status"],
    )
    fail_status = False
    mutations.clear()
    assert cli.main(argv) == 0
    assert (status, mutations) == ("Backlog", ["status"])
    assert json.loads(capsys.readouterr().out)["forward"] == "duplicate_of"
    mutations.clear()
    assert cli.main(argv) == 0
    assert (status, mutations) == ("Backlog", [])
    capsys.readouterr()
    state, canonical, status = "CLOSED", "", "Done"
    assert cli.main(argv) == 1
    assert (state, status, mutations) == ("CLOSED", "Done", ["unmark"])


def test_issue_unblock_accepts_githubs_empty_delete_response(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        method, path = argv[-2:]
        if method == "GET":
            assert path == LINK_TARGET
            return subprocess.CompletedProcess(argv, 0, stdout='{"id":123}')
        assert (method, path) == ("DELETE", f"{LINK_ISSUE}/dependencies/blocked_by/123")
        return subprocess.CompletedProcess(argv, 0, stdout="")

    monkeypatch.setattr("tbhbdev.content.issue.relationships.audit", Mock())
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GH_TOKEN", "test-token")
    monkeypatch.setattr(subprocess, "run", run)
    assert (
        cli.main(["issue", "unblock", "example/demo#7", "--by", "example/other#9"]) == 0
    )
    out, err = capsys.readouterr()
    assert err == ""
    assert json.loads(out)["receipt"]["status"] == "completed"


def test_link_duplicate_dry_run_does_not_write(
    link_api: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    audit = Mock()
    monkeypatch.setattr("tbhbdev.content.issues._audit", audit)
    argv = ["issue", "link", "example/demo#7", "--duplicate-of", "example/other#9"]
    assert cli.main([*argv, "--dry-run"]) == 0
    link_api.graphql.assert_not_called()
    audit.assert_not_called()


PARENT = issue_client.IssueRef("example", "demo", 1)
CHILD = issue_client.IssueRef("example", "demo", 2)
PRIVATE = issue_client.IssueRef("example", "secret", 3)


@dataclass
class LinkFake:
    """Serve canned GitHub reads; a missing path is unreadable."""

    pages: dict[str, object] = field(default_factory=dict)

    def put(
        self,
        ref: issue_client.IssueRef,
        kind: str = "Task",
        parent: issue_client.IssueRef | None = None,
        children: int = 0,
    ) -> None:
        self.pages[ref.path] = {
            "id": 1000 + ref.number,
            "url": f"https://api.github.com{ref.path}",
            "type": {"name": kind},
            "updated_at": "v1",
            "sub_issues_summary": {"total": children},
            "parent_issue_url": f"https://api.github.com{parent.path}"
            if parent
            else None,
        }

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        assert method == "GET"
        assert payload is None
        if path not in self.pages:
            raise subprocess.CalledProcessError(1, ["gh"])
        return cast("Json", self.pages[path])

    def graphql(self, query: str, variables: Json) -> Json:
        raise AssertionError(query, variables)


def fake_for_link() -> LinkFake:
    api = LinkFake()
    api.put(PARENT, kind="Feature")
    api.put(CHILD)
    api.pages["/repos/example/demo"] = {
        "full_name": "example/demo",
        "visibility": "public",
    }
    api.pages["/repos/example/secret"] = {
        "full_name": "example/secret",
        "visibility": "private",
    }
    return api


@pytest.mark.parametrize(
    ("target", "message"),
    [
        (PARENT, "is a pull request"),
        (PRIVATE, "cannot name a private duplicate target"),
    ],
)
def test_duplicate_refuses_invalid_target(
    target: issue_client.IssueRef,
    message: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    api = fake_for_link()
    api.put(PRIVATE)
    api.pages[PARENT.path] = {"id": 1001, "pull_request": {}}
    monkeypatch.setattr(issues, "GitHubClient", lambda: api)

    argv = ["issue", "link", CHILD.issue_id, "--duplicate-of", target.issue_id]
    assert cli.main(argv) == 1
    assert message in capsys.readouterr().err


def test_sub_issue_returns_numeric_ids() -> None:
    api = fake_for_link()

    assert checks.check_sub_issue(api, PARENT, CHILD) == (1001, 1002)


def test_second_parent_is_refused() -> None:
    api = fake_for_link()
    api.put(CHILD, parent=issue_client.IssueRef("example", "demo", 9))

    with pytest.raises(Refused, match="already has a parent"):
        issues.link_sub_issue(PARENT, CHILD, client=api)


def test_unreadable_endpoint_is_refused() -> None:
    api = fake_for_link()
    del api.pages[CHILD.path]

    with pytest.raises(Refused, match="cannot read"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_endpoint_without_numeric_id_is_refused() -> None:
    api = fake_for_link()
    api.pages[CHILD.path] = {"id": "node"}

    with pytest.raises(Refused, match="cannot read"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_changed_version_is_refused() -> None:
    api = fake_for_link()

    with pytest.raises(Refused, match="changed since it was read"):
        checks.check_sub_issue(api, PARENT, CHILD, versions={CHILD.issue_id: "v0"})


def test_matching_version_is_accepted() -> None:
    api = fake_for_link()

    assert checks.check_sub_issue(api, PARENT, CHILD, versions={CHILD.issue_id: "v1"})


def test_illegal_parent_type_is_refused() -> None:
    api = fake_for_link()
    api.put(PARENT, kind="Task")

    with pytest.raises(Refused, match="cannot have a parent of type Task"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_depth_limit_is_refused() -> None:
    api = fake_for_link()
    above = None
    for number in range(100, 100 + checks.MAX_DEPTH - 1):
        ref = issue_client.IssueRef("example", "demo", number)
        api.put(ref, kind="Feature", parent=above)
        above = ref
    api.put(PARENT, kind="Feature", parent=above)

    with pytest.raises(Refused, match="deeper than 8 levels"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_depth_at_the_limit_is_accepted() -> None:
    api = fake_for_link()
    above = None
    for number in range(100, 100 + checks.MAX_DEPTH - 2):
        ref = issue_client.IssueRef("example", "demo", number)
        api.put(ref, kind="Feature", parent=above)
        above = ref
    api.put(PARENT, kind="Feature", parent=above)

    assert checks.check_sub_issue(api, PARENT, CHILD) == (1001, 1002)


@pytest.mark.parametrize("descendant_children", [0, 1])
def test_adding_a_subtree_checks_the_depth_of_its_descendants(
    descendant_children: int,
) -> None:
    api = fake_for_link()
    above = None
    for number in range(100, 100 + checks.MAX_DEPTH - 3):
        ref = issue_client.IssueRef("example", "demo", number)
        api.put(ref, kind="Feature", parent=above)
        above = ref
    api.put(PARENT, kind="Feature", parent=above)
    api.put(CHILD, children=1)
    descendant = issue_client.IssueRef("example", "demo", 10)
    api.put(descendant, parent=CHILD, children=descendant_children)
    api.pages[f"{CHILD.path}/sub_issues?per_page=100"] = [api.pages[descendant.path]]

    if descendant_children:
        with pytest.raises(Refused, match="deeper than 8 levels"):
            checks.check_sub_issue(api, PARENT, CHILD)
    else:
        assert checks.check_sub_issue(api, PARENT, CHILD) == (1001, 1002)


def test_sub_issue_cycle_is_refused() -> None:
    api = fake_for_link()
    api.put(PARENT, kind="Feature", parent=CHILD)
    api.put(CHILD, kind="Feature")

    with pytest.raises(Refused, match="would form a cycle"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_self_sub_issue_is_refused() -> None:
    api = fake_for_link()

    with pytest.raises(Refused, match="would form a cycle"):
        checks.check_sub_issue(api, PARENT, PARENT)


def test_child_limit_is_refused() -> None:
    api = fake_for_link()
    api.put(PARENT, kind="Feature", children=checks.MAX_CHILDREN)

    with pytest.raises(Refused, match="already has 100 sub-issues"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_dependency_returns_numeric_ids() -> None:
    api = fake_for_link()
    api.pages[f"{CHILD.path}/dependencies/blocked_by?per_page=100"] = []
    api.pages[f"{PARENT.path}/dependencies/blocked_by?per_page=100"] = []

    assert checks.check_dependency(api, CHILD, PARENT) == (1002, 1001)


def test_cross_repository_dependency_on_private_issue_is_refused() -> None:
    api = fake_for_link()
    api.put(PRIVATE)

    with pytest.raises(Refused, match="public issue cannot depend on a private"):
        checks.check_dependency(api, CHILD, PRIVATE)


def test_cross_repository_dependency_from_private_issue_is_accepted() -> None:
    api = fake_for_link()
    api.put(PRIVATE)
    api.pages[f"{PRIVATE.path}/dependencies/blocked_by?per_page=100"] = []
    api.pages[f"{CHILD.path}/dependencies/blocked_by?per_page=100"] = []

    assert checks.check_dependency(api, PRIVATE, CHILD) == (1003, 1002)


def test_dependency_cycle_is_refused() -> None:
    api = fake_for_link()
    api.pages[f"{PARENT.path}/dependencies/blocked_by?per_page=100"] = [
        {"id": 1002, "number": 2, "repository_url": "https://x/repos/example/demo"}
    ]
    api.pages[f"{CHILD.path}/dependencies/blocked_by?per_page=100"] = []

    with pytest.raises(Refused, match="would form a cycle"):
        issues.link_dependency(CHILD, PARENT, client=api)


def test_transitive_dependency_cycle_with_a_shared_blocker_is_refused() -> None:
    api = fake_for_link()
    intermediate = issue_client.IssueRef("example", "demo", 4)
    shared = issue_client.IssueRef("example", "demo", 5)
    api.put(intermediate)
    api.put(shared)
    api.pages[f"{PARENT.path}/dependencies/blocked_by?per_page=100"] = [
        api.pages[shared.path],
        api.pages[intermediate.path],
    ]
    api.pages[f"{intermediate.path}/dependencies/blocked_by?per_page=100"] = [
        api.pages[shared.path],
        api.pages[CHILD.path],
    ]
    api.pages[f"{shared.path}/dependencies/blocked_by?per_page=100"] = []

    with pytest.raises(Refused, match="would form a cycle"):
        checks.check_dependency(api, CHILD, PARENT)


def test_self_dependency_is_refused() -> None:
    api = fake_for_link()

    with pytest.raises(Refused, match="cannot depend on itself"):
        checks.check_dependency(api, CHILD, CHILD)
