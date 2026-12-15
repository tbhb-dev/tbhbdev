# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Issue writes and retries through a shared agent gh budget."""

import hashlib
import json
import os
import shlex
import sys
from pathlib import Path

import pytest

from tbhbdev import cli
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.gh_app.shim import SHIM_MARK
from tbhbdev.testing.files import read_jsonl
from tbhbdev.testing.fixtures.fake_tool import pythonpath, write_fake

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
        (
            ["POST graphql", "projectItems("],
            {
                "data": {
                    "node": {
                        "projectItems": {
                            "nodes": [
                                {
                                    "project": {
                                        "title": "Work",
                                        "owner": {"login": ISSUE.owner},
                                    },
                                    "fieldValueByName": {"name": "In review"},
                                }
                            ]
                        }
                    }
                }
            },
        ),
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
