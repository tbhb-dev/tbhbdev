import argparse
import json
from hashlib import sha256
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev.content import issue_export

if TYPE_CHECKING:
    from pathlib import Path

_ISSUE: dict[str, object] = {
    "address": "o/source#7",
    "node_id": "issue-node",
    "revisions": {"updated_at": "2026-01-01T00:00:00Z", "body_edited_at": None},
}
_PAYLOADS = {
    "plan_order": [["plan-a", "o/source#7", 3]],
    "leases": [{"issue": "o/source#7", "owner": "agent"}],
    "retries": [{"issue": "o/source#7", "attempt": 2}],
    "timers": [{"key": "retry", "due_at": "2026-01-02T00:00:00Z"}],
    "seen_revisions": [{"issue": "o/source#7", "revision": 1}],
    "completed_keys": ["done"],
    "watcher_history": ["opened", "updated"],
    "picker": [{"id": "issue-node", "plan_positions": {"plan-a": 3}}],
    "precedent": [{"address": "o/source#7", "body": "A ruling"}],
}


class _Reader:
    problems: tuple[str, ...] = ()

    def summaries(self, _repos: list[str], _ref: None) -> list[dict[str, object]]:
        return [_ISSUE.copy()]

    def details(self, row: dict[str, object], *_args: object) -> None:
        row.update(relations={})

    def related(self, *_args: object, **_kwargs: object) -> list[object]:
        return []


@pytest.fixture
def recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setattr(issue_export, "_GitHubReader", _Reader)
    root = tmp_path / "recovery"
    root.mkdir()
    payloads = {}
    for name, records in _PAYLOADS.items():
        pages = []
        for number, record in enumerate(records, 1):
            raw = json.dumps([record]).encode()
            (root / f"{name}-{number}.json").write_bytes(raw)
            pages.append(sha256(raw).hexdigest())
        payloads[name] = {"count": len(records), "pages": pages}
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "watermarks": {"start": 0, "end": 0},
                "repositories": ["o/source"],
                "revisions": {
                    "o/source#7": {
                        "node_id": "issue-node",
                        "github": _ISSUE["revisions"],
                        "journal": None,
                    }
                },
                "payloads": payloads,
            }
        ),
        encoding="utf-8",
    )
    return root


def _export(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> tuple[int | None, dict[str, object]]:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="verb")
    issue_export.add_flags(
        sub.add_parser, sub.add_parser("list"), sub.add_parser("view"), str
    )
    args = parser.parse_args(["export", "--repo", "O/Source", "--recovery", str(root)])
    status = issue_export.run_if_requested(args)
    return status, json.loads(capsys.readouterr().out)


def test_export_seals_only_after_the_last_journal_page_arrives(
    recovery: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    page = recovery / "watcher_history-2.json"
    saved = page.read_bytes()
    page.unlink()
    status, refused = _export(recovery, capsys)
    assert (status, refused["complete"]) == (1, False)
    assert "manifest_sha256" not in refused

    page.write_bytes(saved)
    status, sealed = _export(recovery, capsys)
    assert (status, sealed["complete"]) == (0, True)
    payloads = cast("dict[str, list[str]]", sealed["payloads"])
    for name, records in _PAYLOADS.items():
        assert [json.loads(raw)[0] for raw in payloads[name]] == records
    assert issue_export.seal_problem(sealed) is None


@pytest.mark.parametrize("field", ["count", "revisions", "watermarks"])
def test_export_refuses_a_manifest_that_does_not_match(
    recovery: Path, capsys: pytest.CaptureFixture[str], field: str
) -> None:
    path = recovery / "manifest.json"
    manifest = json.loads(path.read_bytes())
    if field == "count":
        manifest["payloads"]["plan_order"]["count"] = 2
    else:
        manifest[field] = {}
    path.write_text(json.dumps(manifest), encoding="utf-8")
    status, refused = _export(recovery, capsys)
    assert (status, refused["complete"]) == (1, False)
    assert "manifest_sha256" not in refused


def test_plan_position_and_payload_bytes_are_covered_by_the_seal(
    recovery: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, original = _export(recovery, capsys)
    path = recovery / "plan_order-1.json"
    raw = path.read_bytes().replace(b", 3", b", 4")
    path.write_bytes(raw)
    status, refused = _export(recovery, capsys)
    assert (status, refused["complete"]) == (1, False)
    assert "sha256" in cast("list[str]", refused["problems"])[0]

    path = recovery / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["payloads"]["plan_order"]["pages"] = [sha256(raw).hexdigest()]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    status, changed = _export(recovery, capsys)
    assert status == 0
    assert original["manifest_sha256"] != changed["manifest_sha256"]

    [issue] = cast("list[dict[str, object]]", changed["issues"])
    issue["node_id"] = "other-node"
    assert "sha256" in (issue_export.seal_problem(changed) or "")
    issue["node_id"] = "issue-node"
    payloads = cast("dict[str, list[str]]", changed["payloads"])
    payloads["plan_order"][0] += " "
    assert "sha256" in (issue_export.seal_problem(changed) or "")
