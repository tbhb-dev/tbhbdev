# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""In-memory GitHub client for issue creation tests."""

from typing import TYPE_CHECKING, cast

from tbhbdev.support.gh_command import GHCommandError

if TYPE_CHECKING:
    from tbhbdev.support.json import Json

REPO = "tbhb-dev/tbhbdev"
_FIELDS: dict[str, tuple[str, str, list[str]]] = {
    "ID": ("F_ID", "TEXT", []),
    "Readiness": (
        "F_READY",
        "SINGLE_SELECT",
        ["Draft", "Needs info", "Parked", "Ready"],
    ),
    "Work status": ("F_WORK", "SINGLE_SELECT", ["Backlog", "Todo"]),
    "Priority": ("F_PRIO", "SINGLE_SELECT", ["High", "Low"]),
}


class FakeGitHub:
    """Answer the REST and GraphQL calls of an issue create in memory."""

    def __init__(self) -> None:
        self.repo = REPO
        self.visibility = "public"
        self.unreachable = False
        self.apps: list[str] = []
        self.calls: list[str] = []
        self.issue: Json = {}
        self.issue_overrides: Json = {}
        self.fields = _FIELDS.copy()
        self.values: dict[str, str] = {}
        self.work_status: str | None = None
        self.fail_set = False
        self.stale_id: str | None = None
        self.stale_status: str | None = None
        self.work_title = "Work"
        self.work_options = ["Backlog", "Todo"]

    def configure(self, _repo: str, *, app: str = "issues", **_kwargs: object) -> None:
        """Record the writing App like the real client."""
        self.apps.append(app)

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        self.calls.append(f"{method} {path.removeprefix(f'/repos/{self.repo}')}")
        if self.unreachable:
            raise GHCommandError(
                1, ["gh", "api"], "", "error connecting to api.github.com\n"
            )
        if path == f"/repos/{self.repo}":
            return {"full_name": self.repo, "visibility": self.visibility}
        if path.endswith("/issues/3"):
            return {"type": {"name": "Feature"}}
        if path.endswith("/issues/2645"):
            return {"id": 26450, "state": "open", "type": {"name": "Epic"}}
        if path.endswith("/issues/2645/sub_issues"):
            assert method == "POST"
            assert payload == {"sub_issue_id": self.issue["id"]}
            parent_path = path.removesuffix("/sub_issues")
            self.issue["parent_issue_url"] = f"https://api.github.com{parent_path}"
            return {}
        if method == "POST":
            assert payload is not None
            self.issue = {
                **payload,
                "number": 7,
                "id": 70,
                "node_id": "I_7",
                "type": {"name": payload["type"]},
                "labels": [
                    {"name": name} for name in cast("list[str]", payload["labels"])
                ],
            }
            return {"number": 7}
        return {**self.issue, **self.issue_overrides}

    def graphql(self, query: str, variables: Json) -> Json:
        handlers = {
            "setIssueFieldValue": self._set_fields,
            "issueFieldValues": self._read_fields,
            "issueFields(": self._declared,
            "projectsV2": self._work_project,
            "addProjectV2ItemById": self._add_item,
            "updateProjectV2ItemFieldValue": self._set_status,
            'fieldValueByName(name: "Status")': self._read_status,
        }
        return next(h for marker, h in handlers.items() if marker in query)(variables)

    def _read_status(self, _variables: Json) -> Json:
        item = {
            "project": {"id": "PVT_work"},
            "fieldValueByName": {"name": self.stale_status or self.work_status},
        }
        return {"data": {"node": {"projectItems": {"nodes": [item]}}}}

    def _add_item(self, _variables: Json) -> Json:
        self.calls.append("add item")
        return {"data": {"addProjectV2ItemById": {"item": {"id": "ITEM"}}}}

    def _set_status(self, variables: Json) -> Json:
        assert variables["field"] == "F_STATUS"
        option = cast("str", cast("Json", variables["value"])["singleSelectOptionId"])
        self.work_status = option.removeprefix("WORK_")
        return {}

    def _set_fields(self, variables: Json) -> Json:
        if self.fail_set:
            self.fail_set = False
            message = "GitHub is unavailable"
            raise RuntimeError(message)
        names = {spec[0]: name for name, spec in self.fields.items()}
        for sent in cast("list[Json]", variables["fields"]):
            name = names[cast("str", sent["fieldId"])]
            value = sent.get("textValue") or sent.get("singleSelectOptionId")
            self.values[name] = cast("str", value).removeprefix("O_")
        if "Todo" in self.values.values() and "Ready" not in self.values.values():
            message = "Readiness must be Ready for this Work status"
            raise RuntimeError(message)
        return {}

    def _read_fields(self, _variables: Json) -> Json:
        values = {**self.values, "ID": self.stale_id or self.values["ID"]}
        nodes = [
            {("text" if name == "ID" else "selected"): value, "field": {"name": name}}
            for name, value in values.items()
        ]
        return {
            "data": {"repository": {"issue": {"issueFieldValues": {"nodes": nodes}}}}
        }

    def _declared(self, _variables: Json) -> Json:
        nodes = [
            {"id": id_, "name": name, "dataType": kind, "visibility": "ALL"}
            | {"options": [{"id": f"O_{o}", "name": o} for o in options]}
            for name, (id_, kind, options) in self.fields.items()
        ]
        return {"data": {"organization": {"issueFields": {"nodes": nodes}}}}

    def _work_project(self, _variables: Json) -> Json:
        options = [{"id": f"WORK_{name}", "name": name} for name in self.work_options]
        status = {"id": "F_STATUS", "name": "Status", "options": options}
        fields: Json = {"nodes": [{"name": "Readiness"}, status]}
        project = {"id": "PVT_work", "title": self.work_title, "fields": fields}
        return {"data": {"organization": {"projectsV2": {"nodes": [project]}}}}
