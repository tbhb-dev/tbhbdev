"""Responses for the native issue status reads that a close makes."""

from dataclasses import dataclass, field
from typing import cast

lazy from tbhbdev.support.json import Json

_STATUSES = (
    ("PS_Backlog", "Backlog"),
    ("PS_Done", "Done"),
)
_STATUS_BY_ID = dict(_STATUSES)


def status_reply(query: str, status: str) -> Json | None:
    """Answer the status, project Status, and planning status reads, else None."""
    if "planningStatuses(" in query:
        nodes = {"nodes": [{"id": sid, "name": name} for sid, name in _STATUSES]}
        return {"data": {"organization": {"planningStatuses": nodes}}}
    if "projectItems(" in query:
        item = {"project": {"title": "Work"}, "fieldValueByName": {"name": status}}
        other = {"project": {"title": "Other"}, "fieldValueByName": {"name": "Todo"}}
        return {"data": {"node": {"projectItems": {"nodes": [other, item]}}}}
    if "issue(number" in query:
        issue = {"status": {"id": "PS", "name": status}}
        return {"data": {"repository": {"issue": issue}}}
    return None


@dataclass
class NativeStatusClient:
    """Serve native status reads, record status writes, and pass the rest on."""

    status: str = "In review"
    status_writes: list[Json] = field(default_factory=list)

    def other_graphql(self, query: str, variables: Json) -> Json:
        """Answer a GraphQL call that is not about the native status."""
        raise NotImplementedError

    def graphql(self, query: str, variables: Json) -> Json:
        if (reply := status_reply(query, self.status)) is not None:
            return reply
        if "setIssueStatus(" not in query:
            return self.other_graphql(query, variables)
        self.status = _STATUS_BY_ID[cast("str", variables["status"])]
        self.status_writes.append(variables)
        return {}
