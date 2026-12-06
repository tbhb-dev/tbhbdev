import importlib
import json
import uuid
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev import cli
from tbhbdev.content import issue_journal, issues

if TYPE_CHECKING:
    from pathlib import Path


def _setup_pilot_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pilot: list[str]
) -> Path:
    cfg = tmp_path / "config" / "tbhbdev"
    cfg.mkdir(parents=True)
    entries = ", ".join(f'"{r}"' for r in pilot)
    (cfg / "config.toml").write_text(
        f"[issues]\npilot = [{entries}]\n", encoding="utf-8"
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(
        "tbhbdev.pull_request.close.trailer", lambda _e: "Generated-by: test"
    )
    monkeypatch.setattr("tbhbdev.content.issues._scan", lambda *_a, **_kw: None)
    return cfg / "config.toml"


class _RecordingCreateClient:
    def __init__(self, *, mode: str = "ok") -> None:
        self.calls: list[tuple[str, str, object]] = []
        self.created: dict[str, dict[str, object]] = {}
        self.mode, self.next_num = mode, 10

    def rest(self, method: str, path: str, payload: object = None) -> dict[str, object]:
        self.calls.append((method, path, payload))
        if method == "GET" and path.count("/") == 3 and path.startswith("/repos/"):
            return {"full_name": path.removeprefix("/repos/"), "visibility": "public"}
        if method == "POST" and path.endswith("/issues"):
            p = cast("dict[str, object]", payload)
            n, self.next_num = self.next_num, self.next_num + 1
            ip = f"{path}/{n}"
            lbls = [{"name": str(x)} for x in cast("list[object]", p.get("labels", []))]
            asgs = [
                {"login": str(x)} for x in cast("list[object]", p.get("assignees", []))
            ]
            body: object = (
                None
                if self.mode == "nobody"
                else (
                    str(p["body"]).replace('"id":', "bad")
                    if self.mode == "badrec"
                    else p["body"]
                )
            )
            self.created[ip] = {
                "number": n,
                "id": 900 + n,
                "url": f"https://github.com{ip}",
                "title": p["title"],
                "body": body,
                "type": {"name": p["type"]},
                "labels": lbls,
                "assignees": asgs,
                **(
                    {"fields": {"work-type": "Wrong"}}
                    if self.mode == "mismatch"
                    else {}
                ),
            }
            return {"number": n, "id": 900 + n, "node_id": f"ISSUE_{n}"}
        if method == "GET" and path.endswith("/issues/8"):
            return {"id": 88, "type": {"name": "Feature"}}
        return self.created.get(path, {})


def test_typed_create_parity_dry_run_and_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    close_mod = importlib.import_module("tbhbdev.pull_request.close")
    _setup_pilot_env(monkeypatch, tmp_path, ["tbhb-dev/tbhbdev"])
    bf = tmp_path / "t.md"
    bf.write_text("verification:\n- The preview loads after retry.\n", encoding="utf-8")
    t = "Add a report preview retry button"
    base = [
        "create",
        "--repo",
        "tbhb-dev/tbhbdev",
        "--type",
        "Task",
        "--title",
        t,
        "--body-file",
        str(bf),
        "--label",
        "area:reports",
        "--assignee",
        "octocat",
        "--field",
        "work-type=Planned",
        "--parent",
        "8",
        "--reason",
        "Pilot",
        "--json",
    ]
    dc = _RecordingCreateClient()
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: dc)
    assert cli.main(["issue", *base, "--dry-run", "--request-id", "r1"]) == 0
    pv = json.loads(capsys.readouterr().out)
    assert pv["dry_run"]
    assert set(pv["operations"]) >= {"create_issue", "verify_issue", "link_sub_issue"}
    assert not any(m == "POST" for m, _, _ in dc.calls)

    sc, lc = _RecordingCreateClient(), _RecordingCreateClient()
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: sc)
    assert cli.main(["issue", *base, "--request-id", "r1"]) == 0
    s_out, s_err = capsys.readouterr()
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: lc)
    assert (
        close_mod.main(["issue", *base, "--request-id", "r2"], prog="tbhbdev issue")
        == 0
    )
    l_out, l_err = capsys.readouterr()
    assert s_err == l_err == ""
    sd, ld = json.loads(s_out), json.loads(l_out)
    assert sd["title"] == ld["title"]
    assert sd["labels"] == ld["labels"] == ["area:reports"]
    assert sd["assignees"] == ld["assignees"] == ["octocat"]
    assert uuid.UUID(sd["id"]).version in (4, 7)
    assert sd["receipt"]["status"] == "completed"
    assert [c[:2] for c in sc.calls] == [c[:2] for c in lc.calls]

    # Checked create without --field or --parent, inside an active journal request.
    mc = _RecordingCreateClient()
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: mc)
    with issue_journal.IssueJournal().request("r-no-field"):
        assert (
            cli.main(
                [
                    "issue",
                    "create",
                    "--repo",
                    "tbhb-dev/tbhbdev",
                    "--type",
                    "Research",
                    "--title",
                    t,
                    "--body-file",
                    str(bf),
                    "--json",
                ]
            )
            == 0
        )
    capsys.readouterr()


def test_typed_create_refusals_and_pilot_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _setup_pilot_env(monkeypatch, tmp_path, ["tbhb-dev/tbhbdev"])
    bf = tmp_path / "t.md"
    bf.write_text("verification:\n- The preview loads after retry.\n", encoding="utf-8")
    t = "Add a report preview retry button"
    base = [
        "create",
        "--repo",
        "tbhb-dev/tbhbdev",
        "--type",
        "Task",
        "--title",
        t,
        "--body-file",
        str(bf),
        "--label",
        "area:reports",
        "--assignee",
        "octocat",
        "--field",
        "work-type=Planned",
        "--parent",
        "8",
        "--reason",
        "Pilot",
        "--json",
    ]
    for mode, msg in (
        ("mismatch", "mismatch"),
        ("nobody", "missing body"),
        ("badrec", "invalid record"),
    ):
        bc = _RecordingCreateClient(mode=mode)
        monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda bc=bc: bc)
        assert cli.main(["issue", *base, "--request-id", f"r-{mode}"]) == 1
        out, err = capsys.readouterr()
        assert msg in err.lower()
        assert json.loads(out)["status"] != "completed"
        assert "verify_issue" in json.loads(out)["pending_steps"]
        assert not any(p.endswith("/sub_issues") for _, p, _ in bc.calls)

    with pytest.raises(SystemExit) as exc:
        cli.main(["issue", *base, "--field", "bad"])
    assert exc.value.code == 2

    out_cmd = [
        "issue",
        "create",
        "--repo",
        "tbhb-dev/other",
        "--type",
        "Task",
        "--title",
        t,
        "--body-file",
        str(bf),
        "--parent",
        "8",
        "--json",
    ]
    assert cli.main(out_cmd) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "outside the configured pilot" in err

    cfg.write_text("[issues]\npilot = []\n", encoding="utf-8")
    with pytest.raises(issues.Refused, match="non-empty"):
        issues.is_pilot_repo("tbhb-dev/tbhbdev")
    cfg.write_text("[other]\n", encoding="utf-8")
    assert not issues.is_pilot_repo("tbhb-dev/tbhbdev")
    cfg.write_text("not = [toml\n", encoding="utf-8")
    with pytest.raises(issues.Refused, match="cannot read config"):
        issues.is_pilot_repo("tbhb-dev/tbhbdev")
