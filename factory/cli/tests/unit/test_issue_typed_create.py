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


def _setup(mp: pytest.MonkeyPatch, tmp: Path) -> None:
    cfg = tmp / "config" / "tbhbdev"
    cfg.mkdir(parents=True)
    (cfg / "config.toml").write_text('[issues]\npilot = ["tbhb-dev/tbhbdev"]\n')
    mp.setenv("XDG_CONFIG_HOME", str(tmp / "config"))
    mp.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp / "journal"))
    mp.setenv("TBHBDEV_AUDIT_LOG", str(tmp / "audit.jsonl"))
    mp.setattr("tbhbdev.content.issues._scan", lambda *_a, **_kw: None)


class _Client:
    def __init__(self, *, mismatch: bool = False, fail_get: bool = False) -> None:
        self.calls: list[tuple[str, str, object]] = []
        self.created: dict[str, dict[str, object]] = {}
        self.mismatch, self.fail_get, self.n = mismatch, fail_get, 10

    def graphql(self, query: str, variables: dict[str, object]) -> dict[str, object]:
        self.calls.append(("GRAPHQL", query, variables))
        if "node(id:" in query:
            return {"data": {"node": {"id": variables["project"], "public": True}}}
        if "addProjectV2ItemById" in query:
            return {"data": {"addProjectV2ItemById": {"item": {"id": "PVTI_1"}}}}
        return {
            "data": {
                "updateProjectV2ItemFieldValue": {"projectV2Item": {"id": "PVTI_1"}}
            }
        }

    def rest(self, m: str, p: str, payload: object = None) -> dict[str, object]:
        self.calls.append((m, p, payload))
        if m == "GET" and p.count("/") == 3 and p.startswith("/repos/"):
            return {"full_name": p.removeprefix("/repos/"), "visibility": "public"}
        if m == "POST" and p.endswith("/issues"):
            d = cast("dict[str, object]", payload)
            n, self.n = self.n, self.n + 1

            def _kv(k: str, f: str) -> list[dict[str, str]]:
                return [{f: str(x)} for x in cast("list[object]", d.get(k, []))]

            self.created[f"{p}/{n}"] = {
                "number": n,
                "id": 900 + n,
                "node_id": f"ISSUE_{n}",
                "title": d["title"],
                "body": d["body"],
                "type": {"name": d["type"]},
                "labels": _kv("labels", "name"),
                "assignees": _kv("assignees", "login"),
                **({"fields": {"work-type": "Wrong"}} if self.mismatch else {}),
            }
            return {"number": n, "id": 900 + n, "node_id": f"ISSUE_{n}"}
        if m == "GET" and self.fail_get and p in self.created:
            raise subprocess.CalledProcessError(1, ["gh", "api", p], stderr="HTTP 500")
        return self.created.get(p, {})


def test_checked_create_dry_run_replay_and_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup(monkeypatch, tmp_path)
    kw: dict[str, object] = {
        "issue_type": "Task",
        "labels": ["area:reports"],
        "assignees": ["octocat"],
        "fields": {"work-type": {"text": "Planned"}},
        "verify": True,
    }
    dc = _Client()
    pv = cast(
        "dict[str, object]",
        issues.create_issue(
            "tbhb-dev/tbhbdev", _T, _B, client=dc, dry_run=True, request_id="r1", **kw
        ),
    )  # type: ignore[arg-type]
    assert pv["dry_run"]
    assert not any(m == "POST" for m, _, _ in dc.calls)

    out1: dict[str, object] = {}
    ref = issues.create_issue(
        "tbhb-dev/tbhbdev",
        _T,
        _B,
        client=_Client(),
        request_id="r1",
        receipt_out=out1,
        **kw,
    )  # type: ignore[arg-type]
    assert isinstance(ref, issues.IssueRef)
    item = cast("dict[str, object]", out1["item"])
    assert item["assignees"] == ["octocat"]
    assert uuid.UUID(str(item["id"])).version in (4, 7)

    out2: dict[str, object] = {}
    issues.create_issue(
        "tbhb-dev/tbhbdev",
        _T,
        _B,
        client=_Client(),
        request_id="r1",
        receipt_out=out2,
        **kw,
    )  # type: ignore[arg-type]
    assert cast("dict[str, object]", out2["receipt"])["status"] == "completed"

    with issue_journal.IssueJournal().request("r-no-field"):
        issues.create_issue(
            "tbhb-dev/tbhbdev",
            _T,
            _B,
            client=_Client(),
            issue_type="Research",
            dry_run=True,
            verify=True,
        )
        issues.create_issue(
            "tbhb-dev/tbhbdev",
            _T,
            _B,
            client=_Client(),
            issue_type="Research",
            verify=True,
        )

    bad_out: dict[str, object] = {}
    with pytest.raises(Refused, match="mismatch"):
        issues.create_issue(
            "tbhb-dev/tbhbdev",
            _T,
            _B,
            client=_Client(mismatch=True),
            request_id="r-bad",
            receipt_out=bad_out,
            **kw,
        )  # type: ignore[arg-type]
    assert (
        "verify_issue" in cast("dict[str, object]", bad_out["receipt"])["pending_steps"]
    )

    with pytest.raises(Refused, match="outside the configured pilot"):
        issues.create_issue(
            "tbhb-dev/other", _T, _B, client=_Client(), issue_type="Task"
        )


def test_project_and_verify_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup(monkeypatch, tmp_path)
    kw: dict[str, object] = {
        "issue_type": "Task",
        "fields": {"work-type": {"text": "Planned"}},
        "project": "PVT_1",
        "verify": True,
    }
    pv = cast(
        "dict[str, object]",
        issues.create_issue(
            "tbhb-dev/tbhbdev",
            _T,
            _B,
            client=_Client(),
            dry_run=True,
            request_id="rp1",
            **kw,
        ),
    )  # type: ignore[arg-type]
    assert pv["operations"] == [
        "create_issue",
        "add_to_project",
        "set_project_field:work-type",
        "verify_issue",
    ]

    c1 = _Client()
    issues.create_issue("tbhb-dev/tbhbdev", _T, _B, client=c1, request_id="rp2", **kw)  # type: ignore[arg-type]
    gql = [(p, v) for m, p, v in c1.calls if m == "GRAPHQL"]
    assert any("addProjectV2ItemById" in q and v["project"] == "PVT_1" for q, v in gql)
    assert any(
        "updateProjectV2ItemFieldValue" in q and v["field"] == "work-type"
        for q, v in gql
    )

    fc, fail_out = _Client(fail_get=True), {}
    fkw: dict[str, object] = {
        "issue_type": "Task",
        "fields": {"work-type": {"text": "Planned"}},
        "verify": True,
    }
    with pytest.raises(Refused, match="cannot verify"):
        issues.create_issue(
            "tbhb-dev/tbhbdev",
            _T,
            _B,
            client=fc,
            request_id="r-get-fail",
            receipt_out=fail_out,
            **fkw,
        )  # type: ignore[arg-type]
    assert cast("dict[str, object]", fail_out["receipt"])["pending_steps"] == (
        "verify_issue",
    )

    fc.fail_get = False
    ok_out: dict[str, object] = {}
    issues.create_issue(
        "tbhb-dev/tbhbdev",
        _T,
        _B,
        client=fc,
        request_id="r-get-fail",
        receipt_out=ok_out,
        **fkw,
    )  # type: ignore[arg-type]
    assert cast("dict[str, object]", ok_out["receipt"])["status"] == "completed"
    assert sum(1 for m, p, _ in fc.calls if m == "POST" and p.endswith("/issues")) == 1

    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert not issues.is_pilot_repo("tbhb-dev/tbhbdev")
    pv2 = cast(
        "dict[str, object]",
        issues.create_issue(
            "tbhb-dev/other",
            _T,
            _B,
            client=_Client(),
            issue_type="Research",
            project="PVT_1",
            dry_run=True,
        ),
    )
    assert "project" in pv2
