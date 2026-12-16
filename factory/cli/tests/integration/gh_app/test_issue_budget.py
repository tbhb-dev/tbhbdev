# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Issue writes and retries through a shared agent gh budget."""

import hashlib
import json
import os
import shlex
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import cast, override

import pytest

from tbhbdev import cli
from tbhbdev.content.issue import link_edges
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.content.model import Refused
from tbhbdev.gh_app.shim import SHIM_MARK
from tbhbdev.testing.fakes.native_status import NativeStatusClient, duplicate_reply
from tbhbdev.testing.files import read_jsonl
from tbhbdev.testing.fixtures.fake_tool import pythonpath, write_fake
lazy from tbhbdev.support.json import Json

pytestmark = pytest.mark.usefixtures("private_issue_scans")

ISSUE = IssueRef("example", "demo", 2)
BLOCKERS = [IssueRef("example", "demo", n) for n in (3, 4)]
DEPENDENCIES = f"{ISSUE.path}/dependencies/blocked_by"
LINK = [
    "issue",
    "link",
    ISSUE.issue_id,
    *(f"--blocked-by={blocker.issue_id}" for blocker in BLOCKERS),
    "--request-id=link",
]
FAKE_GH = """
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
if args == ["api", "rate_limit"]:
    print(json.dumps({"resources": {"core": {"remaining": 5000}}}))
    raise SystemExit(0)

api, method_flag, method, endpoint, *options = args
assert (api, method_flag) == ("api", "--method")
payload = json.load(sys.stdin) if options == ["--input", "-"] else {}
root = Path(__file__).parent
log = root / "calls.jsonl"
index = len(log.read_text().splitlines()) if log.exists() else 0
expected, response = json.loads((root / "responses.json").read_text())[index]
operation = f"{method} {endpoint}"
assert operation == expected[0], (operation, expected)
if endpoint == "graphql":
    assert expected[1] in payload["query"], payload
elif len(expected) > 1:
    assert payload == expected[1], payload
budget = Path(os.environ["TEST_GH_BUDGET"])
count = len(json.loads(budget.read_text())["calls"]) if budget.exists() else 0
with log.open("a") as stream:
    stream.write(json.dumps({"count": count}) + "\\n")
print(json.dumps(response))
"""


@pytest.fixture
def gh_budget(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, Path]:
    """Install the real shim before the fake gh and isolate their state."""
    src = Path(__file__).resolve().parents[3] / "src"
    real = tmp_path / "real"
    real.mkdir()
    write_fake(real / "gh", FAKE_GH)
    shim = tmp_path / "data" / "tbhbdev" / "agent-bin"
    shim.mkdir(parents=True)
    wrapper = shim / "gh"
    wrapper.write_text(
        f"#!/bin/sh\n{SHIM_MARK}\n"
        f"PYTHONPATH={shlex.quote(pythonpath(src))} "
        f'exec {shlex.quote(sys.executable)} -m tbhbdev gh-shim "$@"\n'
    )
    wrapper.chmod(0o755)
    budget_dir = tmp_path / "state" / "tbhbdev" / "gh-budget"
    digest = hashlib.sha256(b"TBHB_GH_ROOT_SESSION=issue-budget-test").hexdigest()
    budget = budget_dir / f"{digest}.json"
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, (shim, real))))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("TBHB_GH_ROOT_SESSION", "issue-budget-test")
    monkeypatch.setenv("TEST_GH_BUDGET", str(budget))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GH_TOKEN", "fake-token")
    monkeypatch.delenv("TBHBDEV_RUN_LOG", raising=False)
    return real, budget


def _issue(ref: IssueRef) -> dict[str, object]:
    return {"id": ref.number, "node_id": "I2", "state": "open", "url": ref.path}


def _link_calls() -> list[tuple[list[object], object]]:
    calls: list[tuple[list[object], object]] = []
    for blocker in BLOCKERS:
        calls.extend(
            (
                ([f"GET {ISSUE.path}"], _issue(ISSUE)),
                ([f"GET {blocker.path}"], _issue(blocker)),
                ([f"GET {blocker.path}/dependencies/blocked_by?per_page=100"], ()),
                (
                    [f"POST {DEPENDENCIES}", {"issue_id": blocker.number}],
                    _issue(blocker),
                ),
            )
        )
    return calls


def _field_values(status: str) -> object:
    nodes = [
        {"field": {"name": "Readiness"}, "selected": "Ready"},
        {"field": {"name": "Work status"}, "selected": status},
    ]
    return {"repository": {"issue": {"issueFieldValues": {"nodes": nodes}}}}


def _native_status(status: str) -> object:
    return {"data": {"repository": {"issue": {"status": {"name": status}}}}}


def _transition_calls() -> list[tuple[list[object], object]]:
    statuses = {"nodes": [{"id": "review", "name": "In review"}]}
    repo = {"full_name": "example/demo", "visibility": "private"}
    return [
        ([f"GET {ISSUE.path}"], _issue(ISSUE)),
        (
            ["POST graphql", "planningStatuses("],
            {"data": {"organization": {"planningStatuses": statuses}}},
        ),
        (["POST graphql", "issueFieldValues("], {"data": _field_values("Todo")}),
        (["POST graphql", "{ status {"], _native_status("Todo")),
        (["GET /repos/example/demo"], repo),
        (["POST graphql", "setIssueStatus("], {"data": {}}),
        (["POST graphql", "{ status {"], _native_status("In review")),
        (["GET /repos/example/demo"], repo),
        ([f"POST {ISSUE.path}/comments"], {"id": 42}),
    ]


def _assert_counts(real: Path, budget: Path, total: int) -> None:
    assert [call["count"] for call in read_jsonl(real / "calls.jsonl")] == list(
        range(1, total + 1)
    )
    assert len(json.loads(budget.read_text())["calls"]) == total
    assert set(budget.parent.glob("*.json")) == {budget, budget.with_name("core.json")}


def test_links_and_review_transition_share_one_budget(
    gh_budget: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    real, budget = gh_budget
    link_calls = _link_calls()
    transition_calls = _transition_calls()
    (real / "responses.json").write_text(json.dumps([*link_calls, *transition_calls]))

    assert cli.main(LINK) == 0, capsys.readouterr().err
    results = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [result["target"] for result in results] == [
        ref.issue_id for ref in BLOCKERS
    ]
    assert [result["receipt"]["status"] for result in results] == ["completed"] * 2
    _assert_counts(real, budget, len(link_calls))

    argv = [
        "issue",
        "transition",
        ISSUE.issue_id,
        "--status",
        "In review",
        "--reason",
        "Ready for review",
        "--request-id=review",
    ]
    assert cli.main(argv) == 0, capsys.readouterr().err
    receipt = json.loads(capsys.readouterr().out)["receipt"]
    assert receipt["completed_steps"] == ["set_work_status", "add_comment"]
    assert receipt["data"]["comment_id"] == 42
    _assert_counts(real, budget, len(link_calls) + len(transition_calls))


def test_link_resumes_from_pending_receipt_after_budget_refusal(
    gh_budget: tuple[Path, Path], config_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    real, budget = gh_budget
    calls = _link_calls()
    limit = len(calls) - 1
    (real / "responses.json").write_text(json.dumps(calls))
    config_file.write_text(f"[gh_budget]\nhourly_limit = {limit}\n")

    assert cli.main(LINK) == 1
    refusal = capsys.readouterr()
    assert f"its budget of {limit} per hour" in refusal.err
    assert "request ID link" in refusal.err
    assert json.loads(refusal.out)["target"] == BLOCKERS[0].issue_id
    journal = IssueJournal()
    first = journal.receipt("link:0")
    pending = journal.receipt("link:1")
    assert first is not None
    assert first.status == "completed"
    assert pending is not None
    assert pending.completed_steps == ("resolve_endpoint",)
    assert pending.pending_steps == ("link_dependency",)
    _assert_counts(real, budget, limit)

    config_file.write_text(f"[gh_budget]\nhourly_limit = {len(calls)}\n")
    assert cli.main(LINK) == 0, capsys.readouterr().err
    assert journal.receipt("link:0") == first
    completed = journal.receipt("link:1")
    assert completed is not None
    assert completed.opaque_marker == pending.opaque_marker
    assert completed.completed_steps == ("resolve_endpoint", "link_dependency")
    assert completed.pending_steps == ()
    _assert_counts(real, budget, len(calls))


_DUP_ISSUE = IssueRef("example", "demo", 1)
_DUP_TARGET = IssueRef("example", "demo", 2)


class _ConcurrentDuplicateClient(NativeStatusClient):
    """Fake GitHub client supporting injected failures and pause barriers."""

    def __init__(self) -> None:
        super().__init__(status="Done")
        self._lock = threading.Lock()
        self.state = "CLOSED"
        self.canonical: str | None = "I_node_2"
        self.unmarked = False
        self.unlinks = 0
        self.reopens = 0
        self.fail_op: str | None = None
        self.pause_op: str | None = None
        self.entered: threading.Event | None = None
        self.release: threading.Event | None = None

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        assert (method, payload) == ("GET", None)
        number = int(path.rsplit("/", 1)[1])
        return {"id": 1000 + number, "node_id": f"I_node_{number}", "url": path}

    def _pause_if_requested(self, op: str) -> None:
        with self._lock:
            should_pause = self.pause_op == op
            if should_pause:
                self.pause_op = None
            entered = self.entered
            release = self.release
        if should_pause and entered is not None and release is not None:
            entered.set()
            assert release.wait(timeout=5)

    @override
    def other_graphql(self, query: str, variables: Json) -> Json:
        if "timelineItems(" in query:
            with self._lock:
                return duplicate_reply(
                    self.state, self.canonical, unmarked=self.unmarked
                )
        for op in ("unmarkIssueAsDuplicate", "reopenIssue"):
            if f"{op}(" in query:
                self._pause_if_requested(op)
                with self._lock:
                    if self.fail_op == op:
                        msg = f"simulated failure in {op}"
                        raise OSError(msg)
                    if op == "unmarkIssueAsDuplicate":
                        self.unlinks += 1
                        self.unmarked = True
                        sent = cast("dict[str, str]", variables["input"])
                        assert sent == {
                            "duplicateId": "I_node_1",
                            "canonicalId": "I_node_2",
                        }
                        return {
                            "data": {
                                "unmarkIssueAsDuplicate": {
                                    "duplicate": {"state": self.state}
                                }
                            }
                        }
                    self.reopens += 1
                    self.state = "OPEN"
                    return {"data": {"reopenIssue": {"issue": {"state": "OPEN"}}}}
        msg = f"unexpected GraphQL query: {query}"
        raise AssertionError(msg)


def _run_concurrent_retries(api: _ConcurrentDuplicateClient, pause_op: str) -> None:
    api.fail_op = None
    entered = threading.Event()
    release = threading.Event()
    api.pause_op = pause_op
    api.entered = entered
    api.release = release
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(
            link_edges.write_duplicate, api, _DUP_ISSUE, _DUP_TARGET, remove=True
        )
        try:
            assert entered.wait(timeout=5)
            second = pool.submit(
                link_edges.write_duplicate, api, _DUP_ISSUE, _DUP_TARGET, remove=True
            )
            with pytest.raises(link_edges.DuplicateRemovalInProgressError) as refused:
                second.result(timeout=5)
            assert isinstance(refused.value, Refused)
        finally:
            release.set()
        first.result(timeout=5)


def test_concurrent_duplicate_removal_retries_run_unlink_and_reopen_once(
    tmp_path: Path,
) -> None:
    journal = tmp_path / "journal"
    api = _ConcurrentDuplicateClient()
    api.fail_op = "unmarkIssueAsDuplicate"

    with pytest.raises(OSError, match="simulated failure in unmarkIssueAsDuplicate"):
        link_edges.write_duplicate(api, _DUP_ISSUE, _DUP_TARGET, remove=True)
    assert len(list(journal.glob("unmark-*.pending"))) == 1
    assert (api.unlinks, api.reopens, len(api.status_writes)) == (0, 0, 0)

    _run_concurrent_retries(api, "unmarkIssueAsDuplicate")
    assert (api.unlinks, api.reopens, len(api.status_writes)) == (1, 1, 1)
    assert api.status == "Backlog"
    assert list(journal.glob("unmark-*.pending")) == []


def test_unfinished_duplicate_removal_retry_leaves_marker_for_next_retry(
    tmp_path: Path,
) -> None:
    journal = tmp_path / "journal"
    api = _ConcurrentDuplicateClient()
    api.fail_op = "reopenIssue"

    with pytest.raises(OSError, match="simulated failure in reopenIssue"):
        link_edges.write_duplicate(api, _DUP_ISSUE, _DUP_TARGET, remove=True)
    assert (api.unlinks, api.reopens) == (1, 0)
    assert len(list(journal.glob("unmark-*.pending"))) == 1

    with pytest.raises(OSError, match="simulated failure in reopenIssue"):
        link_edges.write_duplicate(api, _DUP_ISSUE, _DUP_TARGET, remove=True)
    assert (api.unlinks, api.reopens) == (1, 0)
    assert len(list(journal.glob("unmark-*.pending"))) == 1

    _run_concurrent_retries(api, "reopenIssue")
    assert (api.unlinks, api.reopens, len(api.status_writes)) == (1, 1, 1)
    assert api.status == "Backlog"
    assert list(journal.glob("unmark-*.pending")) == []
