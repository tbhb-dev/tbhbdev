"""Responses for the native issue status reads that a close makes."""

from dataclasses import dataclass, field

lazy from tbhbdev.support.json import Json

_PLANNING_STATUSES = (
    "Backlog",
    "Todo",
    "In progress",
    "In review",
    "Done",
    "Not planned",
    "Duplicate",
)
_STATE_REASONS = {
    "Done": "COMPLETED",
    "Not planned": "NOT_PLANNED",
    "Duplicate": "DUPLICATE",
}
_UNSET = object()


def status_reply(query: str, status: str, state_reason: object = _UNSET) -> Json | None:
    """Answer the status, project Status, and planning status reads, else None."""
    if "planningStatuses(" in query:
        nodes = {
            "nodes": [{"id": f"PS_{name}", "name": name} for name in _PLANNING_STATUSES]
        }
        return {"data": {"organization": {"planningStatuses": nodes}}}
    if "projectItems(" in query:
        item = {"project": {"title": "Work"}, "fieldValueByName": {"name": status}}
        other = {"project": {"title": "Other"}, "fieldValueByName": {"name": "Todo"}}
        return {"data": {"node": {"projectItems": {"nodes": [other, item]}}}}
    if "issue(number" in query:
        reason = _STATE_REASONS.get(status) if state_reason is _UNSET else state_reason
        issue = {"status": {"id": "PS", "name": status}, "stateReason": reason}
        return {"data": {"repository": {"issue": issue}}}
    return None


def duplicate_reply(
    state: str, canonical: str | None, *, unmarked: bool = False
) -> Json:
    """Answer an issue duplicate timeline read."""
    kind = "UnmarkedAsDuplicateEvent" if unmarked else "MarkedAsDuplicateEvent"
    nodes = [{"__typename": kind, "canonical": {"id": canonical}}] if canonical else []
    return {"data": {"node": {"state": state, "timelineItems": {"nodes": nodes}}}}


@dataclass
class NativeStatusClient:
    """Serve native status reads, record status writes, and pass the rest on."""

    status: str = "In review"
    state_reason: str | None = None
    status_writes: list[Json] = field(default_factory=list)

    def other_graphql(self, query: str, variables: Json) -> Json:
        """Answer a GraphQL call that is not about the native status."""
        raise NotImplementedError

    def graphql(self, query: str, variables: Json) -> Json:
        reason: object = _UNSET if self.state_reason is None else self.state_reason
        if (reply := status_reply(query, self.status, reason)) is not None:
            return reply
        if "setIssueStatus(" not in query:
            return self.other_graphql(query, variables)
        self.status = str(variables["status"]).removeprefix("PS_")
        self.state_reason = _STATE_REASONS.get(self.status)
        self.status_writes.append(variables)
        return {}
