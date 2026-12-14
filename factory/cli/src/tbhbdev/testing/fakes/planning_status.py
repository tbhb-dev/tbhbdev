"""GraphQL answers for the native issue status, shaped like the GitHub API."""

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from tbhbdev.support.json import Json

PLANNING_STATUSES = ("Draft", "Backlog", "Todo", "In progress", "In review", "Done")


class PlanningStatusFake:
    """Answer `planningStatuses` and record each `setIssueStatus` write."""

    issue_status: str | None = None

    def _planning_statuses(self, _variables: Json) -> Json:
        nodes = [{"id": f"PS_{name}", "name": name} for name in PLANNING_STATUSES]
        return {"data": {"organization": {"planningStatuses": {"nodes": nodes}}}}

    def _set_issue_status(self, variables: Json) -> Json:
        self.issue_status = cast("str", variables["status"]).removeprefix("PS_")
        return {}
