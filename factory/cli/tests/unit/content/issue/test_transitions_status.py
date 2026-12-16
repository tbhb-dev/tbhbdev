"""Verify every transition reads the Work project Status back and matches it."""

from dataclasses import dataclass, field
from typing import cast

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.content import issues
from tbhbdev.content.issues import TransitionContext
lazy from tbhbdev.support.json import Json

_REF = issues.IssueRef("example", "demo", 7)
_READY = {"selected": "Ready", "field": {"name": "Readiness"}}
_STATUSES: list[Json] = [
    {"id": f"PS_{name}", "name": name} for name in issues.OPEN_WORK_STATUSES
]


@dataclass
class _Client:
    issue: Json = field(default_factory=lambda: {"state": "open"})
    status: str | None = None
    project: str | None = None
    project_follows: bool = True

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        _ = path
        if method == "POST":
            return {"id": 900, **(payload or {})}
        if method == "PATCH":
            self.issue["state"] = "open"
        return {
            "node_id": "ISSUE",
            "full_name": "example/demo",
            "visibility": "private",
            **self.issue,
        }

    def graphql(self, query: str, variables: Json) -> Json:
        if "planningStatuses(" in query:
            return {
                "data": {"organization": {"planningStatuses": {"nodes": _STATUSES}}}
            }
        if "setIssueStatus(" in query:
            self.status = cast("str", variables["status"]).removeprefix("PS_")
            if self.project_follows:
                self.project = self.status
            return {"data": {"setIssueStatus": {"issue": {"id": variables["issue"]}}}}
        if "issueFieldValues(" in query:
            return {
                "data": {
                    "repository": {"issue": {"issueFieldValues": {"nodes": [_READY]}}}
                }
            }
        if "projectItems(" in query:
            value = None if self.project is None else {"name": self.project}
            item = {"project": {"title": "Work"}, "fieldValueByName": value}
            return {"data": {"node": {"projectItems": {"nodes": [item]}}}}
        status_value = (
            None if self.status is None else {"id": "PS", "name": self.status}
        )
        return {"data": {"repository": {"issue": {"status": status_value}}}}


@pytest.fixture(autouse=True)
def _no_scan(mocker: MockerFixture) -> None:
    mocker.patch.object(issues, "_scan", autospec=True, return_value=None)


@pytest.mark.parametrize("status", issues.OPEN_WORK_STATUSES)
def test_each_transition_leaves_project_status_equal_to_work_status(
    status: str,
) -> None:
    client = _Client()
    issues.move_issue(_REF, status, "Ready.", ctx=TransitionContext(client=client))
    assert client.project == status

    reopened = _Client(issue={"state": "closed"})
    ctx = TransitionContext(client=reopened)
    issues.reopen_issue(_REF, status=status, reason="Ready.", ctx=ctx)
    assert reopened.project == status


def test_a_transition_fails_when_the_project_status_disagrees() -> None:
    client = _Client(project_follows=False)
    with pytest.raises(RuntimeError, match="Work project Status"):
        issues.move_issue(
            _REF, "In review", "Ready.", ctx=TransitionContext(client=client)
        )
