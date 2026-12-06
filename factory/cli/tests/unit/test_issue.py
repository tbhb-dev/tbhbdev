import json
import uuid
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cli, issue_import, issue_status

if TYPE_CHECKING:
    from pathlib import Path


LEGACY_NOTES = (
    issue_status.LegacyNote("open", "Feature", "Open"),
    issue_status.LegacyNote("unverified", "Chore", "Unverified"),
    issue_status.LegacyNote("verified-gap", "Feature", "Verified"),
    issue_status.LegacyNote("verified-ready", "Feature", "Verified", ready=True),
    issue_status.LegacyNote("done-merged", "Feature", "Done", merged_pr=True),
    issue_status.LegacyNote("done-bare", "Feature", "Done"),
    issue_status.LegacyNote("proposal", "Decision", "Proposed"),
)


def test_legacy_status_mapping_and_receipt() -> None:
    mapped, receipt = issue_status.map_statuses(LEGACY_NOTES)

    assert {m.id: m.work_status for m in mapped} == {
        "open": "Draft",
        "unverified": "Draft",
        "verified-gap": "Draft",
        "verified-ready": "Ready",
        "done-merged": "Merged",
        "done-bare": "Draft",
        "proposal": "Draft",
    }
    assert all(m.reason for m in mapped)
    assert receipt == {
        "open": "Open",
        "unverified": "Unverified",
        "verified-gap": "Verified",
        "verified-ready": "Verified",
        "done-merged": "Done",
        "done-bare": "Done",
        "proposal": "Proposed",
    }


def test_decision_check_lists_proposed() -> None:
    assert issue_status.proposed_decisions(LEGACY_NOTES) == ["proposal"]


def test_unverified_defect_is_not_mapped() -> None:
    note = issue_status.LegacyNote("bug", "Defect", "Unverified")

    with pytest.raises(ValueError, match="Unverified Defect"):
        issue_status.map_statuses([note])


def test_check(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "issues.md"
    source.write_text(
        """### out-3/initiative.md
type: Initiative
title: Reports reach every team
criteria:
- People receive their reports
owner: example
repo: demo

### epic
type: Epic
title: Weekly report delivery
criteria:
- Weekly reports arrive on Monday
parent: out-3/initiative.md

### feature
type: Feature
labels: [tech-debt, security-debt, ]
title: Operators can schedule weekly reports
criteria:
- Operators choose a weekday
- Reports arrive that weekday
evidence: First line
Second line
parent: epic
blocked-by: epic, out-3/initiative.md

### task
type: Task
title: Add a schedule picker
verification:
- The picker shows all weekdays
parent: feature
duplicate-of: feature
""",
        encoding="utf-8",
    )
    entries = set(tmp_path.iterdir())
    assert cli.main(["issue", "import", str(source), "--check"]) == 0
    assert capsys.readouterr() == ("Checked 4 issue blocks.\n", "")
    blocks, findings = issue_import.read(source.read_text(encoding="utf-8"))
    assert findings == []
    feature = blocks["feature"]
    assert feature.labels == ("tech-debt", "security-debt")
    assert feature.evidence == "First line\nSecond line"
    assert feature.blocked_by == ("epic", "out-3/initiative.md")
    assert blocks["task"].verification == ("The picker shows all weekdays",)
    assert set(tmp_path.iterdir()) == entries


def test_check_maps_legacy_statuses_and_emits_receipt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "legacy.md"
    source.write_text(
        """### init
type: Initiative
title: Reports reach every team
criteria:
- People receive their reports
status: Open

### epic
type: Epic
title: Weekly report delivery
criteria:
- Weekly reports arrive on Monday
parent: init
status: Verified

### feat-ready
type: Feature
title: Operators can schedule weekly reports
criteria:
- Operators choose a weekday
- Reports arrive that weekday
parent: epic
status: Verified
ready: true

### feat-merged
type: Feature
title: Teams can export weekly reports
criteria:
- Teams select export format
- Reports export cleanly
parent: epic
status: Done
merged-pr: true

### feat-done-bare
type: Feature
title: Teams can archive weekly reports
criteria:
- Teams select archive action
- Reports move to archive
parent: epic
status: Done

### chore-unverified
type: Chore
title: Clean up stale report drafts
criteria:
- Stale drafts are removed
status: Unverified

### proposal
type: Decision
title: Adopt weekly report schedule
status: Proposed
""",
        encoding="utf-8",
    )
    entries = set(tmp_path.iterdir())
    assert cli.main(["issue", "import", str(source), "--check"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    report = json.loads(captured.out)
    assert report["checked"] == 7
    mappings = {entry["id"]: entry for entry in report["mappings"]}
    assert {k: v["work_status"] for k, v in mappings.items()} == {
        "init": "Draft",
        "epic": "Draft",
        "feat-ready": "Ready",
        "feat-merged": "Merged",
        "feat-done-bare": "Draft",
        "chore-unverified": "Draft",
        "proposal": "Draft",
    }
    assert all(v["reason"] for v in mappings.values())
    assert report["receipt"] == {
        "init": "Open",
        "epic": "Verified",
        "feat-ready": "Verified",
        "feat-merged": "Done",
        "feat-done-bare": "Done",
        "chore-unverified": "Unverified",
        "proposal": "Proposed",
    }
    assert report["proposed_decisions"] == ["proposal"]
    assert set(tmp_path.iterdir()) == entries


def test_check_mixed_status_and_status_free_blocks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "mixed.md"
    source.write_text(
        """### init
type: Initiative
title: Reports reach every team
criteria:
- People receive their reports

### epic
type: Epic
title: Weekly report delivery
criteria:
- Weekly reports arrive on Monday
parent: init
status: Verified
""",
        encoding="utf-8",
    )
    assert cli.main(["issue", "import", str(source), "--check"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    report = json.loads(captured.out)
    assert report["checked"] == 2
    assert len(report["mappings"]) == 1
    assert report["mappings"][0]["id"] == "epic"
    assert report["mappings"][0]["work_status"] == "Draft"
    assert report["mappings"][0]["reason"]
    assert report["receipt"] == {"epic": "Verified"}
    assert report["proposed_decisions"] == []


def test_check_refuses_unverified_defect_and_malformed_booleans(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    defect_file = tmp_path / "defect.md"
    defect_file.write_text(
        """### bug
type: Defect
title: Reports fail when exported on Monday
criteria:
- Export succeeds on Monday
status: Unverified
""",
        encoding="utf-8",
    )
    assert cli.main(["issue", "import", str(defect_file), "--check"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Refused bug:" in captured.err
    assert "Unverified Defect" in captured.err

    bool_file = tmp_path / "bad_bool.md"
    bool_file.write_text(
        """### feat
type: Chore
title: Clean up stale report drafts
criteria:
- Stale drafts are removed
status: Verified
ready: yes

### other
type: Chore
title: Archive old report drafts
criteria:
- Old drafts are archived
status: Done
merged-pr: 1
""",
        encoding="utf-8",
    )
    assert cli.main(["issue", "import", str(bool_file), "--check"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Refused feat: ready must be true or false" in captured.err
    assert "Refused other: merged-pr must be true or false" in captured.err


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("", [("<file>", "expected issue blocks starting with ###")]),
        (
            "preamble\n###\n### a\ntype: Chore\n### a\n",
            [
                ("<file>", "expected issue blocks starting with ###"),
                ("<missing id>", "missing or repeated id"),
                ("a", "missing or repeated id"),
            ],
        ),
        ("### a\nlabels: tech-debt", [("a", "labels must be in brackets")]),
        (
            "### a\ncriteria: text",
            [("a", "criteria and verification must use list items")],
        ),
        ("### a\ntype: Task\ntype: Chore", [("a", "repeated field type")]),
        ("### a\nprose", [("a", "expected a field or a list item")]),
    ],
)
def test_read_refusals(source: str, expected: list[tuple[str, str]]) -> None:
    _, findings = issue_import.read(source)
    assert [(entry.id, entry.rule) for entry in findings] == expected


def test_check_refusals(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "issues.md"
    source.write_text(
        """### task
type: Task
criteria:
- Unsupported criteria
blocked-by: feature, missing, absent

### epic
type: Epic
parent: feature
duplicate-of: debt

### feature
type: Feature
parent: task
blocked-by: task
criteria:
- One criterion

### debt
type: debt
parent: epic
duplicate-of: absent

### other
type: Incident
title: Reports fail every Monday
parent: absent

### loop
type: Problem
title: All report runs fail
parent: loop
duplicate-of: loop
""",
        encoding="utf-8",
    )
    assert cli.main(["issue", "import", str(source), "--check"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        "Refused task: Task must have no criteria (count 1)",
        "Refused task: Task verification must be 1 to 3 (count 0)",
        "Refused task: Task requires a parent (count 0)",
        "Refused epic: criteria must be 1 to 6 (count 0)",
        "Refused epic: Epic requires a parent of type Initiative (count 1)",
        "Refused feature: criteria must be 2 to 5 (count 1)",
        "Refused feature: parent is a Task (count 1)",
        "Refused feature: Feature requires a parent of type Epic (count 1)",
        "Refused debt: unknown type (count 1)",
        "Refused other: unknown parent target (count 1)",
        "Refused loop: parent cycle (count 1)",
        "Refused task: unknown blocked-by target (count 2)",
        "Refused task: blocked-by cycle (count 1)",
        "Refused feature: blocked-by cycle (count 1)",
        "Refused debt: unknown duplicate-of target (count 1)",
        "Refused loop: duplicate-of cycle (count 1)",
        "Warning task: title shape",
        "Warning epic: title shape",
        "Warning feature: title shape",
        "Warning debt: title shape",
    ]


@pytest.mark.parametrize(
    ("title", "warning"),
    [
        ("Bad.", True),
        ("Telecommunications infrastructure", True),
        ("Can people view reports!", True),
        ("[UI] Can people view reports?", True),
        ("Can people view reports", True),
        ("Can people view reports?", False),
    ],
)
def test_title_warning(title: str, warning: bool) -> None:
    blocks, _ = issue_import.read(f"### a\ntype: Spike\ntitle: {title}")
    assert issue_import.title_warning(blocks["a"]) is warning


@pytest.mark.parametrize(
    ("type_", "field", "minimum", "maximum"),
    [
        ("Initiative", "criteria", 1, 6),
        ("Epic", "criteria", 1, 6),
        ("Feature", "criteria", 2, 5),
        ("Defect", "criteria", 1, 3),
        ("Chore", "criteria", 1, 3),
        ("Spike", "criteria", 1, 3),
        ("Task", "verification", 1, 3),
    ],
)
def test_item_count_limits(type_: str, field: str, minimum: int, maximum: int) -> None:
    for size in (minimum - 1, minimum, maximum, maximum + 1):
        source = f"### entry\ntype: {type_}\n{field}:\n" + "- Reports arrive\n" * size
        blocks, _ = issue_import.read(source)
        counts = [
            finding.count
            for finding in issue_import.check(blocks)
            if field in finding.rule
        ]
        assert counts == ([] if minimum <= size <= maximum else [size])


def test_cycle_does_not_refuse_a_predecessor() -> None:
    edges: dict[str, tuple[str, ...]] = {"a": ("b",), "b": ("c",), "c": ("b",)}
    assert not issue_import.in_cycle("a", edges)
    assert issue_import.in_cycle("b", edges)
    assert issue_import.in_cycle("c", edges)


def test_unreadable_input(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["issue", "import", str(tmp_path / "missing"), "--check"]) == 2
    assert "cannot read issue blocks" in capsys.readouterr().err


def _rec(name: str, col: str, key: str, **kw: object) -> issue_import.SourceRecord:
    return issue_import.SourceRecord(name, col, name.encode(), request_key=key, **kw)  # type: ignore[arg-type]


def test_freeze_inventory_preserves_ids_and_persists_birth_v7(tmp_path: Path) -> None:
    v4_id, v7_id = str(uuid.uuid4()), "018f4b2a-7c00-7000-8000-000000000001"
    bdir, imap = tmp_path / "b", tmp_path / "id-map.json"
    pos = (("plans/roadmap.md", 1),)
    records = [
        _rec(
            "issues/o1.md",
            "issues",
            "k1",
            id=v4_id,
            aliases=("issues/old.md",),
            plan_positions=pos,
            repo="tbhb-dev/tbhbdev",
        ),
        _rec(
            "issues/o2.md",
            "issues",
            "k2",
            plan_positions=pos,
            repo="tbhb-dev/tbhbdev",
            birth_time_ms=1796510000000,
        ),
        _rec("plans/roadmap.md", "plans", "kp", id=v7_id, repo="tbhb-dev/tbhbdev"),
        _rec("archive/other.md", "archive", "ka2", repo="tbhb-dev/tbhbdev"),
        _rec(
            "archive/ep.md",
            "archive",
            "ka1",
            repo="tbhb-dev/tbhbdev",
            required_endpoint=True,
        ),
        _rec("decisions/2026-12-01.md", "decisions", "kd1", date="2026-12-01"),
        _rec("issues/drop.md", "issues", "kdr", disposition="dropped"),
        _rec("issues/adopt.md", "issues", "kad", disposition="adopted"),
        _rec("issues/split.md", "issues", "ksp", disposition="split"),
    ]
    manifest = issue_import.freeze_inventory(records, backup_dir=bdir, id_map_path=imap)
    by_name = {e.name: e for e in manifest.entries}
    assert by_name["issues/o1.md"].id == v4_id
    assert by_name["plans/roadmap.md"].id == v7_id
    gen_id = by_name["issues/o2.md"].id
    assert uuid.UUID(gen_id).version == 7
    persisted = json.loads(imap.read_text(encoding="utf-8"))
    assert persisted["issues/o2.md"] == gen_id
    assert persisted["issues/old.md"] == v4_id
    companion = issue_import.PRIVATE_COMPANION_REPO
    assert by_name["decisions/2026-12-01.md"].repo == companion
    assert by_name["issues/split.md"].repo == companion
    assert manifest.archive_ids == (
        by_name["archive/ep.md"].id,
        by_name["archive/other.md"].id,
    )
    assert manifest.counts == {
        "open_issues": 5,
        "open_plans": 1,
        "archive": 2,
        "required_closed_endpoints": 1,
        "decisions": 1,
        "dropped": 1,
        "adopted": 1,
        "split": 1,
    }


def test_freeze_rebuild_after_rename_and_restore_backup(tmp_path: Path) -> None:
    bdir, imap, rdir = tmp_path / "b", tmp_path / "id-map.json", tmp_path / "restored"
    ep = _rec("archive/ep.md", "archive", "req-a", required_endpoint=True)
    first = issue_import.freeze_inventory(
        [_rec("issues/old.md", "issues", "req-1"), ep],
        backup_dir=bdir,
        id_map_path=imap,
    )
    second = issue_import.freeze_inventory(
        [_rec("issues/new.md", "issues", "req-1", aliases=("issues/old.md",)), ep],
        backup_dir=bdir,
        id_map_path=imap,
    )
    assert [e.id for e in second.entries] == [e.id for e in first.entries]
    assert second.counts == first.counts
    assert second.archive_ids == first.archive_ids
    restored_digest = issue_import.restore_backup(bdir, rdir)
    assert restored_digest == second.digest
    assert (rdir / "issues/new.md").read_bytes() == b"issues/new.md"
    (bdir / "issues/new.md").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="hash mismatch"):
        issue_import.restore_backup(bdir, tmp_path / "tampered")
    manifest_path = bdir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["digest"] = "invalid"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="manifest digest mismatch"):
        issue_import.restore_backup(bdir, tmp_path / "invalid-manifest")


def test_freeze_rejects_collisions_and_bad_destinations(tmp_path: Path) -> None:
    v7 = "018f4b2a-7c00-7000-8000-000000000001"
    cases = [
        (
            [
                _rec("issues/a.md", "issues", "dup"),
                _rec("decisions/b.md", "decisions", "dup"),
            ],
            "duplicate request key",
        ),
        (
            [
                _rec("issues/a.md", "issues", "k1", id=v7),
                _rec("decisions/b.md", "decisions", "k2", id=v7),
            ],
            "identity collision",
        ),
        (
            [
                _rec("issues/a.md", "issues", "k1", aliases=("issues/old.md",)),
                _rec("issues/b.md", "issues", "k2", id=v7, aliases=("issues/old.md",)),
            ],
            "alias collision for issues/old.md",
        ),
        (
            [_rec("unknown/a.md", "unknown", "k1")],
            "invalid collection or disposition",
        ),
        (
            [_rec("issues/a.md", "issues", "k1", disposition="unknown")],
            "invalid collection or disposition",
        ),
        (
            [
                _rec(
                    "decisions/2026-12-01.md",
                    "decisions",
                    "k3",
                    repo="tbhb-dev/other",
                    date="2026-12-01",
                )
            ],
            "destination",
        ),
        (
            [_rec("issues/bad.md", "issues", "k4", id=str(uuid.uuid1()))],
            "UUID v4 or v7",
        ),
    ]
    for records, match in cases:
        with pytest.raises(ValueError, match=match):
            issue_import.freeze_inventory(
                records, backup_dir=tmp_path / "b", id_map_path=tmp_path / "id.json"
            )


def test_freeze_rejects_non_object_id_map(tmp_path: Path) -> None:
    id_map = tmp_path / "id.json"
    id_map.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="id map must be a JSON object"):
        issue_import.freeze_inventory([], backup_dir=tmp_path / "b", id_map_path=id_map)


def test_freeze_rejects_backup_path_escape(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="path escapes root"):
        issue_import.freeze_inventory(
            [_rec("../escape.md", "issues", "k1")],
            backup_dir=tmp_path / "b",
            id_map_path=tmp_path / "id.json",
        )
    assert not (tmp_path / "escape.md").exists()
