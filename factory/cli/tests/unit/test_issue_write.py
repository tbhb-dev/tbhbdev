import json
import shlex
import subprocess
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev import cli
from tbhbdev.pull_request import close as close_mod

if TYPE_CHECKING:
    from pathlib import Path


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
        "--label a --assignee u --field w=P --parent 8"
    )
    return ["create", "--title", "Add retry button", *shlex.split(flags), "--json"]


class _Client:
    def __init__(self, *, fail_get: bool = False) -> None:
        self.calls: list[tuple[str, str, object]] = []
        self.created: dict[str, dict[str, object]] = {}
        self.fail_get, self.n = fail_get, 10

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
            }
            return {"number": n, "id": 900 + n, "node_id": f"ISSUE_{n}"}
        if m == "GET" and p.endswith("/8"):
            return {"id": 88, "type": {"name": "Feature"}}
        if m == "GET" and self.fail_get and p in self.created:
            raise subprocess.CalledProcessError(1, ["gh", "api", p], stderr="HTTP 500")
        return self.created.get(p, {})


def test_cli_checked_issue_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _setup(monkeypatch, tmp_path)
    sc = _Client()
    monkeypatch.setattr("tbhbdev.content.issues.GhClient", lambda: sc)
    assert cli.main(["issue", *base, "--dry-run", "--request-id", "r1"]) == 0
    assert "link_sub_issue" in json.loads(capsys.readouterr().out)["operations"]

    assert cli.main(["issue", *base, "--request-id", "r1", "--project", "PVT_1"]) == 0
    assert json.loads(capsys.readouterr().out)["receipt"]["status"] == "completed"

    assert (
        close_mod.main(["issue", *base, "--request-id", "r2"], prog="tbhbdev issue")
        == 0
    )
    assert json.loads(capsys.readouterr().out)["assignees"] == ["u"]

    no_parent = ["issue", *base[:5], "--repo", "tbhb-dev/tbhbdev", "--type", "Research"]
    assert cli.main([*no_parent, "--dry-run"]) == 0
    assert "link_sub_issue" not in json.loads(capsys.readouterr().out)["operations"]
    assert cli.main(no_parent) == 0
    assert "/issues/" in capsys.readouterr().out

    with pytest.raises(SystemExit):
        cli.main(["issue", *base, "--field", "bad"])

    monkeypatch.setattr(
        "tbhbdev.content.issues.GhClient", lambda: _Client(fail_get=True)
    )
    assert cli.main(["issue", *base, "--request-id", "r-fail"]) == 1
    out, err = capsys.readouterr()
    assert json.loads(out)["status"] == "pending"
    assert err.strip()

    oc = ["issue", *base[:5], "--repo", "tbhb-dev/other", "--type", "Task"]
    assert cli.main([*oc, "--parent", "8", "--request-id", "r-other"]) == 1
    assert "outside the configured pilot" in capsys.readouterr().err
