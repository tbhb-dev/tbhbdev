import subprocess
import uuid
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev.content import issue_journal, issues
from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from pathlib import Path

_T = "Add a report preview retry button"
_B = "verification:\n- The preview loads after retry.\n"


class _Client:
    def __init__(self, *, mismatch: bool = False, fail_get: bool = False) -> None:
        self.calls: list[tuple[str, str, object]] = []
        self.created: dict[str, dict[str, object]] = {}
        self.mismatch, self.fail_get, self.n = mismatch, fail_get, 10

    def graphql(self, q: str, v: dict[str, object]) -> dict[str, object]:
        self.calls.append(("GRAPHQL", q, v))
        if "node(id:" in q:
            return {"data": {"node": {"id": v["project"], "public": True}}}
        k = (
            "addProjectV2ItemById"
            if "addProject" in q
            else "updateProjectV2ItemFieldValue"
        )
        val = (
            {"item": {"id": "PVTI_1"}}
            if "add" in k
            else {"projectV2Item": {"id": "PVTI_1"}}
        )
        return {"data": {k: val}}

    def rest(self, m: str, p: str, payload: object = None) -> dict[str, object]:
        self.calls.append((m, p, payload))
        if m == "GET" and p.count("/") == 3 and p.startswith("/repos/"):
            return {"full_name": p.removeprefix("/repos/"), "visibility": "public"}
        if m == "POST" and p.endswith("/issues"):
            d = cast("dict[str, object]", payload)
            n, self.n = self.n, self.n + 1
            self.created[f"{p}/{n}"] = {
                "number": n,
                "id": 900 + n,
                "node_id": f"ISSUE_{n}",
                "title": d["title"],
                "body": d["body"],
                "type": {"name": d["type"]},
                "labels": [
                    {"name": str(x)} for x in cast("list[object]", d.get("labels", []))
                ],
                "assignees": [
                    {"login": str(x)}
                    for x in cast("list[object]", d.get("assignees", []))
                ],
                **({"fields": {"w": "Wrong"}} if self.mismatch else {}),
            }
            return {"number": n, "id": 900 + n, "node_id": f"ISSUE_{n}"}
        if m == "GET" and self.fail_get and p in self.created:
            raise subprocess.CalledProcessError(1, ["gh", "api", p], stderr="HTTP 500")
        return self.created.get(p, {})


def _call(c: _Client, repo: str = "tbhb-dev/tbhbdev", **kw: object) -> object:
    return issues.create_issue(repo, _T, _B, client=c, **kw)  # type: ignore[arg-type]


def test_typed_create(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "config" / "tbhbdev"
    cfg.mkdir(parents=True)
    (cfg / "config.toml").write_text('[issues]\npilot = ["tbhb-dev/tbhbdev"]\n')
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr("tbhbdev.content.issues._scan", lambda *_a, **_kw: None)

    kw: dict[str, object] = {
        "issue_type": "Task",
        "labels": ["a"],
        "assignees": ["u"],
        "fields": {"w": {"text": "P"}},
        "verify": True,
    }
    dc = _Client()
    pv = cast("dict[str, object]", _call(dc, dry_run=True, request_id="r1", **kw))
    assert pv["dry_run"]
    assert not any(m == "POST" for m, _, _ in dc.calls)

    o1: dict[str, object] = {}
    ref = _call(_Client(), request_id="r1", receipt_out=o1, **kw)
    assert isinstance(ref, issues.IssueRef)
    item = cast("dict[str, object]", o1["item"])
    assert item["assignees"] == ["u"]
    assert uuid.UUID(str(item["id"])).version in (4, 7)

    o2: dict[str, object] = {}
    _call(_Client(), request_id="r1", receipt_out=o2, **kw)
    assert cast("dict[str, object]", o2["receipt"])["status"] == "completed"

    with issue_journal.IssueJournal().request("r-no-field"):
        _call(_Client(), issue_type="Research", dry_run=True, verify=True)
        _call(_Client(), issue_type="Research", verify=True)

    bo: dict[str, object] = {}
    with pytest.raises(Refused, match="mismatch"):
        _call(_Client(mismatch=True), request_id="rb", receipt_out=bo, **kw)
    assert "verify_issue" in cast("dict[str, object]", bo["receipt"])["pending_steps"]

    with pytest.raises(Refused, match="outside the configured pilot"):
        _call(_Client(), "tbhb-dev/other", issue_type="Task")

    pv_p = cast(
        "dict[str, object]",
        _call(_Client(), dry_run=True, request_id="rp1", project="PVT_1", **kw),
    )
    assert pv_p["operations"] == [
        "create_issue",
        "add_to_project",
        "set_project_field:w",
        "verify_issue",
    ]

    c1 = _Client()
    _call(c1, request_id="rp2", project="PVT_1", **kw)
    gql = [(p, v) for m, p, v in c1.calls if m == "GRAPHQL" and isinstance(v, dict)]
    assert any(
        "addProjectV2ItemById" in q and v.get("project") == "PVT_1" for q, v in gql
    )
    assert any(
        "updateProjectV2ItemFieldValue" in q and v.get("field") == "w" for q, v in gql
    )

    fc, fo = _Client(fail_get=True), {}
    with pytest.raises(Refused, match="cannot verify"):
        _call(fc, request_id="rgf", receipt_out=fo, **kw)
    assert cast("dict[str, object]", fo["receipt"])["pending_steps"] == (
        "verify_issue",
    )

    fc.fail_get, oo = False, {}
    _call(fc, request_id="rgf", receipt_out=oo, **kw)
    assert cast("dict[str, object]", oo["receipt"])["status"] == "completed"
    assert sum(1 for m, p, _ in fc.calls if m == "POST" and p.endswith("/issues")) == 1

    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert not issues.is_pilot_repo("tbhb-dev/tbhbdev")
    assert isinstance(
        _call(
            _Client(),
            "tbhb-dev/other",
            issue_type="Research",
            project="PVT_1",
            dry_run=True,
        ),
        dict,
    )
