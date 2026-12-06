import importlib
import json
import uuid
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev import cli
from tbhbdev.content import issue_journal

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
    return [
        "create",
        "--repo",
        "tbhb-dev/tbhbdev",
        "--type",
        "Task",
        "--title",
        _T,
        "--body-file",
        str(tmp / "t.md"),
        "--label",
        "area:reports",
        "--assignee",
        "octocat",
        "--field",
        "work-type=Planned",
        "--parent",
        "8",
        "--json",
    ]


class _Client:
    def __init__(self, *, mismatch: bool = False) -> None:
        self.calls: list[tuple[str, str, object]] = []
        self.created: dict[str, dict[str, object]] = {}
        self.mismatch, self.n = mismatch, 10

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
                "url": f"https://github.com{p}/{n}",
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
                **({"fields": {"work-type": "Wrong"}} if self.mismatch else {}),
            }
            return {"number": n, "id": 900 + n, "node_id": f"ISSUE_{n}"}
        return (
            {"id": 88, "type": {"name": "Feature"}}
            if m == "GET" and p.endswith("/8")
            else self.created.get(p, {})
        )


def test_typed_create_parity_and_dry_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    close_mod = importlib.import_module("tbhbdev.pull_request.close")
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
    assert (sd["title"], sd["labels"], sd["assignees"]) == (
        ld["title"],
        ["area:reports"],
        ["octocat"],
    )
    assert uuid.UUID(sd["id"]).version in (4, 7)
    assert sd["receipt"]["status"] == "completed"
    assert [c[:2] for c in sc.calls] == [c[:2] for c in lc.calls]

    mc = _Client()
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
                    _T,
                    "--body-file",
                    str(tmp_path / "t.md"),
                    "--json",
                ]
            )
            == 0
        )
    assert cli.main(["issue", *base[:-1]]) == 0
    capsys.readouterr()


def test_typed_create_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _setup(monkeypatch, tmp_path)
    bc = _Client(mismatch=True)
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: bc)
    assert cli.main(["issue", *base, "--request-id", "r-bad"]) == 1
    out, err = capsys.readouterr()
    assert "mismatch" in err.lower()
    assert json.loads(out)["status"] != "completed"
    assert "verify_issue" in json.loads(out)["pending_steps"]
    assert not any(p.endswith("/sub_issues") for _, p, _ in bc.calls)

    with pytest.raises(SystemExit) as exc:
        cli.main(["issue", *base, "--field", "bad"])
    assert exc.value.code == 2

    assert (
        cli.main(
            [
                "issue",
                "create",
                "--repo",
                "tbhb-dev/other",
                "--type",
                "Task",
                "--title",
                _T,
                "--body-file",
                str(tmp_path / "t.md"),
                "--parent",
                "8",
                "--json",
            ]
        )
        == 1
    )
    out, err = capsys.readouterr()
    assert out == ""
    assert "outside the configured pilot" in err
