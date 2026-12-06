import json
import shlex
import subprocess
import uuid
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev import cli
from tbhbdev.content import issue_journal
from tbhbdev.pull_request import close as close_mod

if TYPE_CHECKING:
    from pathlib import Path

_T = "Add a report preview retry button"


def _setup(mp: pytest.MonkeyPatch, tmp: Path) -> list[str]:
    cfg = tmp / "config" / "tbhbdev"
    cfg.mkdir(parents=True)
    (cfg / "config.toml").write_text('[issues]\npilot = ["tbhb-dev/tbhbdev"]\n')
    (tmp / "t.md").write_text("verification:\n- The preview loads after retry.\n")
    mp.setenv("XDG_CONFIG_HOME", str(tmp / "config"))
    mp.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp / "journal"))
    mp.setenv("TBHBDEV_AUDIT_LOG", str(tmp / "audit.jsonl"))
    mp.setattr("tbhbdev.pull_request.close.trailer", lambda _e: "Generated-by: t")
    mp.setattr("tbhbdev.content.issues._scan", lambda *_a, **_kw: None)
    flags = (
        f"--body-file {tmp / 't.md'} --repo tbhb-dev/tbhbdev --type Task "
        "--label area:reports --assignee octocat --field work-type=Planned --parent 8"
    )
    return ["create", "--title", _T, *shlex.split(flags), "--json"]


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
        if m == "GET" and p.endswith("/8"):
            return {"id": 88, "type": {"name": "Feature"}}
        if m == "GET" and self.fail_get and p in self.created:
            raise subprocess.CalledProcessError(1, ["gh", "api", p], stderr="HTTP 500")
        return self.created.get(p, {})


def test_typed_create_parity_dry_run_and_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _setup(monkeypatch, tmp_path)
    dc = _Client()
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: dc)
    assert cli.main(["issue", *base, "--dry-run", "--request-id", "r1"]) == 0
    pv = json.loads(capsys.readouterr().out)
    assert pv["dry_run"]
    assert not any(m == "POST" for m, _, _ in dc.calls)
    assert set(pv["operations"]) >= {"create_issue", "verify_issue", "link_sub_issue"}

    sc, lc = _Client(), _Client()
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: sc)
    assert cli.main(["issue", *base, "--request-id", "r1"]) == 0
    s_out = capsys.readouterr().out
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: lc)
    assert (
        close_mod.main(["issue", *base, "--request-id", "r2"], prog="tbhbdev issue")
        == 0
    )
    sd, ld = json.loads(s_out), json.loads(capsys.readouterr().out)
    assert (sd["title"], sd["labels"]) == (ld["title"], ["area:reports"])
    assert sd["assignees"] == ["octocat"]
    assert sd["receipt"]["status"] == "completed"
    assert uuid.UUID(sd["id"]).version in (4, 7)
    assert [c[:2] for c in sc.calls] == [c[:2] for c in lc.calls]

    mc = _Client()
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: mc)
    with issue_journal.IssueJournal().request("r-no-field"):
        rc = ["issue", *base[:5], "--repo", "tbhb-dev/tbhbdev", "--type", "Research"]
        assert cli.main([*rc, "--dry-run"]) == 0
        assert cli.main([*rc, "--json"]) == 0
    assert cli.main(["issue", *base[:-1]]) == 0
    capsys.readouterr()

    bc = _Client(mismatch=True)
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: bc)
    assert cli.main(["issue", *base, "--request-id", "r-bad"]) == 1
    out, err = capsys.readouterr()
    assert "mismatch" in err.lower()
    assert json.loads(out)["status"] != "completed"
    assert "verify_issue" in json.loads(out)["pending_steps"]
    assert not any(p.endswith("/sub_issues") for _, p, _ in bc.calls)

    with pytest.raises(SystemExit):
        cli.main(["issue", *base, "--field", "bad"])
    oc = ["issue", *base[:5], "--repo", "tbhb-dev/other", "--type", "Task"]
    assert cli.main([*oc, "--parent", "8", "--request-id", "r-other"]) == 1
    assert "outside the configured pilot" in capsys.readouterr().err


def test_project_forwarding_and_verify_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _setup(monkeypatch, tmp_path)
    p_args = ["issue", *base, "--project", "PVT_1"]
    dc = _Client()
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: dc)
    assert cli.main([*p_args, "--dry-run", "--request-id", "rp1"]) == 0
    pv = json.loads(capsys.readouterr().out)
    assert pv["operations"] == [
        "create_issue",
        "add_to_project",
        "set_project_field:work-type",
        "verify_issue",
        "link_sub_issue",
    ]
    assert not any(
        m == "POST" or (m == "GRAPHQL" and "mutation" in p) for m, p, _ in dc.calls
    )

    c1, c2 = _Client(), _Client()
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: c1)
    assert cli.main([*p_args, "--request-id", "rp2"]) == 0
    capsys.readouterr()
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: c2)
    assert close_mod.main([*p_args, "--request-id", "rp3"], prog="tbhbdev issue") == 0
    capsys.readouterr()
    for client in (c1, c2):
        gql = [(p, v) for m, p, v in client.calls if m == "GRAPHQL"]
        assert any(
            "addProjectV2ItemById" in q and v["project"] == "PVT_1" for q, v in gql
        )
        assert any(
            "updateProjectV2ItemFieldValue" in q and v["field"] == "work-type"
            for q, v in gql
        )

    fc = _Client(fail_get=True)
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: fc)
    assert cli.main(["issue", *base, "--request-id", "r-get-fail"]) == 1
    out, err = capsys.readouterr()
    assert err.strip()
    emitted = json.loads(out)
    journal = issue_journal.IssueJournal()
    disk = journal.receipt("r-get-fail")
    assert disk is not None
    assert emitted["status"] == "pending"
    assert emitted["pending_steps"] == ["verify_issue"]
    assert emitted["issue_id"] == disk.issue_id
    assert emitted["pending_steps"] == list(disk.pending_steps)
    assert not any(p.endswith("/sub_issues") for _, p, _ in fc.calls)

    fc.fail_get = False
    assert cli.main(["issue", *base, "--request-id", "r-get-fail"]) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["id"] == str(uuid.UUID(res["id"]))
    assert res["receipt"]["status"] == "completed"
    assert res["receipt"]["completed_steps"] == ["create_issue", "verify_issue"]
    assert sum(1 for m, p, _ in fc.calls if m == "POST" and p.endswith("/issues")) == 1
    assert any(p.endswith("/sub_issues") for _, p, _ in fc.calls)

    # --project selects checked path on its own.
    pc = _Client()
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: pc)
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert (
        cli.main(
            [
                "issue",
                *base[:5],
                "--repo",
                "tbhb-dev/other",
                "--type",
                "Research",
                "--project",
                "PVT_1",
                "--dry-run",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["operations"] == [
        "create_issue",
        "add_to_project",
        "verify_issue",
    ]
