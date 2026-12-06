import io
import json
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev import cli, issue_import

if TYPE_CHECKING:
    from pathlib import Path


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


def test_ids_check_reports_shared_inventory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    issue_id = "12345678-1234-4234-8234-123456789abc"
    decision_id = "12345678-1234-7234-8234-123456789abc"
    source = tmp_path / "inventory.json"
    inventory = {
        "entries": [
            {"name": "decision", "id": decision_id},
            {"name": "issue", "id": f" {issue_id.upper()} ", "aliases": ["old-issue"]},
        ],
        "id_map": {
            "issue": issue_id,
            "old-decision": decision_id,
            "old-issue": issue_id,
        },
    }
    original = json.dumps(inventory).encode("utf-8")
    source.write_bytes(original)

    assert cli.main(["issue", "ids", "check", str(source)]) == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        f"UUID v4 {issue_id}: issue",
        f"UUID v7 {decision_id}: decision",
        f"Alias old-decision: decision ({decision_id})",
        f"Alias old-issue: issue ({issue_id})",
    ]
    assert captured.err == ""
    assert source.read_bytes() == original


def test_ids_check_reports_collisions_and_unresolved_aliases(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shared_id = "12345678-1234-4234-8234-123456789abc"
    missing_id = "12345678-1234-7234-8234-123456789abc"
    unsupported_id = "12345678-1234-1234-8234-123456789abc"
    source = tmp_path / "inventory.json"
    inventory = {
        "entries": [
            {"name": "memory", "id": shared_id},
            {"name": "issue", "id": shared_id, "aliases": ["memory"]},
            {"name": "decision", "aliases": ["old-decision"]},
            {"name": "blank", "id": "  "},
            {"name": "unsupported", "id": unsupported_id},
            {"name": "malformed", "id": "bad-id"},
        ],
        "id_map": {"issue": missing_id, "old-issue": "bad-id"},
    }
    source.write_text(json.dumps(inventory), encoding="utf-8")

    assert cli.main(["issue", "ids", "check", str(source)]) == 1
    captured = capsys.readouterr()
    assert captured.out == f"UUID v4 {shared_id}: issue, memory\n"
    assert captured.err.splitlines() == [
        "Blank ID: decision",
        "Blank ID: blank",
        f"Invalid ID {unsupported_id}: unsupported",
        "Invalid ID bad-id: malformed",
        f"Duplicate ID {shared_id}: issue, memory",
        f"Unresolved alias issue: {missing_id}, issue",
        "Ambiguous alias memory: issue, memory",
        "Unresolved alias old-decision: decision",
        "Unresolved alias old-issue: bad-id",
    ]


@pytest.mark.parametrize(
    ("contents", "expected"),
    [
        (None, "No such file or directory"),
        ("{", "Expecting property name"),
        ("[]", "inventory must be a JSON object"),
        ('{"entries": {}}', "entries must be a JSON array"),
        ('{"entries": [null]}', "entry must be a JSON object"),
        ('{"entries": [{}]}', "record name must be a string"),
    ],
)
def test_ids_check_rejects_unreadable_inventory(
    contents: str | None,
    expected: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "inventory.json"
    if contents is not None:
        source.write_text(contents, encoding="utf-8")

    assert cli.main(["issue", "ids", "check", str(source)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "cannot read ID inventory:" in captured.err
    assert expected in captured.err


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


def finding(code: str, path: str) -> SimpleNamespace:
    return SimpleNamespace(code=code, path=path, message=f"{code} message")


def fake_lint(
    monkeypatch: pytest.MonkeyPatch,
    refusals: tuple[object, ...] = (),
    warnings: tuple[object, ...] = (),
) -> list[tuple[str, str, object, object]]:
    calls: list[tuple[str, str, object, object]] = []

    def lint(
        body: str, kind: str, schemas: object, *, metadata: object = None
    ) -> SimpleNamespace:
        calls.append((body, kind, schemas, metadata))
        return SimpleNamespace(refusals=refusals, warnings=warnings)

    monkeypatch.setattr("tbhbdev.content_vet.lint", lint)
    return calls


def test_lint_reports_findings_by_severity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    draft = tmp_path / "draft.md"
    draft.write_text("# Title\n", encoding="utf-8")
    calls = fake_lint(
        monkeypatch,
        (finding("cue", "blocks.outcome.metrics"),),
        (finding("task-title", "blocks.title.visible"),),
    )
    assert cli.main(["issue", "lint", str(draft), "--type", "task"]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "schema: version 1",
        "error cue [outcome] cue message",
        "warning task-title [title] task-title message",
        "1 errors, 1 warnings.",
    ]
    assert calls[0][:2] == ("# Title\n", "task")


def test_lint_passes_with_warnings_only(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_lint(monkeypatch, (), (finding("joined-checks", "blocks.verification"),))
    monkeypatch.setattr("sys.stdin", io.StringIO("# Title\n"))
    assert cli.main(["issue", "lint", "-", "--type", "feature"]) == 0
    assert "warning joined-checks [verification]" in capsys.readouterr().out


def test_lint_records_the_selected_schemas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = fake_lint(monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO("# Title\n"))
    argv = ["issue", "lint", "-", "--type", "chore", "--schemas", str(tmp_path)]
    assert cli.main(argv) == 0
    assert capsys.readouterr().out.startswith(f"schema: {tmp_path}\n")
    assert calls[0][2] == tmp_path


def test_lint_reads_a_reference_without_the_vault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Client:
        def rest(self, method: str, path: str) -> dict[str, object]:
            assert (method, path) == ("GET", "/repos/o/r/issues/7")
            return {
                "title": "Readers can retry",
                "body": "Body",
                "type": {"name": "Feature"},
            }

    calls = fake_lint(monkeypatch)
    monkeypatch.setattr("tbhbdev.issue.GhClient", Client)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["issue", "lint", "o/r#7"]) == 0
    assert calls[0][:2] == ("# Readers can retry\n\nBody", "feature")


def test_lint_needs_a_type_and_a_readable_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = fake_lint(monkeypatch)
    draft = tmp_path / "draft.md"
    draft.write_text("# Title\n", encoding="utf-8")
    assert cli.main(["issue", "lint", str(draft)]) == 2
    assert cli.main(["issue", "lint", str(tmp_path / "absent.md")]) == 2
    assert calls == []
    assert capsys.readouterr().err.splitlines() == [
        "tbhbdev issue: give --type for this source",
        (
            "tbhbdev issue: cannot read the issue text: [Errno 2] "
            f"No such file or directory: '{tmp_path / 'absent.md'}'"
        ),
    ]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("---\n[1]\n---\n# T\n", "Frontmatter must be a mapping."),
        ("---\ntype: Task\n", "unterminated frontmatter"),
    ],
)
def test_lint_refuses_unreadable_frontmatter(
    text: str,
    message: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls = fake_lint(monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    assert cli.main(["issue", "lint", "-", "--type", "task"]) == 1
    assert calls == []
    assert f"error draft [draft] {message}" in capsys.readouterr().out


def _write_issue_store(path: Path, *, allow_offline: bool = True) -> dict[str, object]:
    payload: dict[str, object] = {
        "allow_offline": allow_offline,
        "issues": [
            {
                "id": "1",
                "title": "Open issue",
                "state": "open",
                "version": 1,
                "comments": [],
            },
            {
                "id": "2",
                "title": "Closed issue",
                "state": "closed",
                "version": 2,
                "comments": [],
            },
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


@pytest.mark.parametrize(
    "case",
    [
        (
            "list",
            "good",
            ["list", "--json", "--offline", "--limit", "1", "--cursor", "0"],
            0,
        ),
        ("list", "good", ["list"], 0),
        ("list", "good", ["list", "--cursor", "2"], 0),
        ("list", "rejected", ["list", "--offline"], 1),
        ("list", "unavailable", ["list", "--snapshot"], 2),
        ("list", "invalid store", ["list"], 2),
        ("list", "malformed", ["list", "--limit", "0"], 64),
        ("list", "malformed", ["list", "--cursor", "bad"], 64),
        (
            "show",
            "good",
            ["show", "1", "--json", "--snapshot", "--limit", "1", "--cursor", "0"],
            0,
        ),
        ("show", "good", ["show", "1"], 0),
        ("show", "rejected", ["show", "999", "--snapshot"], 1),
        ("show", "unavailable", ["show", "1", "--fresh"], 2),
        ("show", "malformed", ["show", "1", "--offline", "--fresh"], 64),
        (
            "update",
            "good",
            [
                "update",
                "1",
                "--title",
                "Updated",
                "--request-id",
                "req-1",
                "--if-version",
                "1",
            ],
            0,
        ),
        ("update", "good", ["update", "1", "--state", "closed"], 0),
        (
            "update",
            "rejected",
            ["update", "1", "--title", "Updated", "--if-version", "99"],
            1,
        ),
        ("update", "unavailable", ["update", "1", "--title", "Updated"], 2),
        ("update", "malformed", ["update", "1", "--if-version", "0"], 64),
        (
            "comment",
            "good",
            [
                "comment",
                "1",
                "--body",
                "Looks good",
                "--request-id",
                "req-2",
                "--if-version",
                "1",
            ],
            0,
        ),
        ("comment", "rejected", ["comment", "999", "--body", "Looks good"], 1),
        ("comment", "unavailable", ["comment", "1", "--body", "Looks good"], 2),
        ("comment", "malformed", ["comment", "1"], 64),
        (
            "reopen",
            "good",
            ["reopen", "2", "--request-id", "req-3", "--if-version", "2"],
            0,
        ),
        ("reopen", "rejected", ["reopen", "1", "--if-version", "1"], 1),
        ("reopen", "unavailable", ["reopen", "2"], 2),
        ("reopen", "malformed", ["reopen", "2", "--request-id", ""], 64),
    ],
)
def test_new_issue_verbs_exit_and_stream_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, list[str], int],
) -> None:
    verb, kind, argv, expected_code = case
    store = tmp_path / "issues.json"
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(store))
    if kind == "invalid store":
        store.write_text("{}", encoding="utf-8")
    elif kind != "unavailable" or verb == "show":
        _write_issue_store(store, allow_offline=(kind != "rejected" or verb != "list"))

    code = cli.main(["issue", *argv])
    captured = capsys.readouterr()
    assert code == expected_code
    if expected_code == 0:
        assert captured.out.strip() != ""
        assert captured.err == ""
    else:
        assert captured.out == ""
        assert captured.err.strip() != ""


@pytest.mark.parametrize(
    "argv",
    [
        [
            "update",
            "1",
            "--title",
            "Dry",
            "--dry-run",
            "--request-id",
            "d1",
            "--if-version",
            "1",
        ],
        [
            "comment",
            "1",
            "--body",
            "Dry comment",
            "--dry-run",
            "--request-id",
            "d2",
            "--if-version",
            "1",
        ],
        ["reopen", "2", "--dry-run", "--request-id", "d3", "--if-version", "2"],
    ],
)
def test_write_dry_run_leaves_issue_untouched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
) -> None:
    store = tmp_path / "issues.json"
    _write_issue_store(store)
    before = store.read_text(encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(store))

    assert cli.main(["issue", *argv]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() != ""
    assert captured.err == ""
    assert store.read_text(encoding="utf-8") == before


def test_read_pagination_and_json_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = tmp_path / "issues.json"
    _write_issue_store(store)
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(store))

    assert (
        cli.main(
            ["issue", "list", "--json", "--snapshot", "--limit", "1", "--cursor", "1"]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    data = json.loads(captured.out)
    assert [item["id"] for item in data["issues"]] == ["2"]


def test_write_updates_version_and_persists(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = tmp_path / "issues.json"
    _write_issue_store(store)
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(store))

    assert (
        cli.main(["issue", "update", "1", "--title", "Renamed", "--if-version", "1"])
        == 0
    )
    assert capsys.readouterr().err == ""
    updated = json.loads(store.read_text(encoding="utf-8"))["issues"][0]
    assert updated["title"] == "Renamed"
    assert updated["version"] == 2


@pytest.mark.parametrize("argv", [["issue", "import"], ["issue"]])
def test_existing_issue_usage_keeps_prior_exit_code(
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2
    assert capsys.readouterr().out == ""


class _FakeIssueClient:
    def __init__(
        self,
        issues: dict[str, dict[str, object]],
        *,
        on_get: object | None = None,
    ) -> None:
        self.issues = issues
        self.calls: list[tuple[str, str, dict[str, object] | None]] = []
        self._on_get = on_get

    def rest(
        self, method: str, path: str, payload: dict[str, object] | None = None
    ) -> dict[str, object]:
        self.calls.append((method, path, payload))
        if method == "GET":
            if path == "/repos/example/demo":
                return {"full_name": "example/demo", "visibility": "private"}
            if callable(self._on_get):
                self._on_get(path, self.issues)
            return cast("dict[str, object]", json.loads(json.dumps(self.issues[path])))
        if method == "PATCH":
            assert payload is not None
            current = self.issues[path]
            for key, value in payload.items():
                if key == "type" and isinstance(value, str):
                    current["type"] = {"name": value}
                else:
                    current[key] = value
            if isinstance(current.get("version"), int):
                version = current["version"]
                assert isinstance(version, int)
                current["version"] = version + 1
            return cast("dict[str, object]", json.loads(json.dumps(current)))
        msg = f"unexpected {method} {path}"
        raise AssertionError(msg)

    def graphql(self, query: str, variables: dict[str, object]) -> dict[str, object]:
        msg = f"unexpected graphql {query} {variables}"
        raise AssertionError(msg)


def _noop_scan(*_args: object, **_kwargs: object) -> None:
    return None


def _find_tool(name: str, **_kwargs: object) -> str:
    return name


def _stub_issue_edit_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: _FakeIssueClient
) -> None:
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr("tbhbdev.issue.GhClient", lambda: client)
    monkeypatch.setattr("tbhbdev.content.issues.root", lambda: tmp_path)
    monkeypatch.setattr("tbhbdev.content.issues.find_tool", _find_tool)
    monkeypatch.setattr("tbhbdev.content.issues.secret_scan.scan", _noop_scan)


def _defect_fixture() -> dict[str, object]:
    body = (
        "## Outcome\n\n"
        "Old outcome.\n\n"
        "## Context\n\n"
        "Keep this context.\n\n"
        '```json tbhbdev-record\n{\n  "version": 1,\n  "values": {\n'
        '    "Severity": "SEV2",\n    "Priority": "P1"\n  }\n}\n```\n'
    )
    return {
        "number": 7,
        "id": 107,
        "node_id": "I_7",
        "title": "Report export fails on Monday",
        "type": {"name": "Defect"},
        "labels": [{"name": "area:cli"}, {"name": "bug"}],
        "assignees": [{"login": "alice"}],
        "version": 1,
        "updated_at": "2026-12-06T10:00:00Z",
        "body": body,
    }


def test_edit_patches_section_and_clears_record_field(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = _defect_fixture()
    client = _FakeIssueClient(
        {"/repos/example/demo/issues/7": json.loads(json.dumps(before))}
    )
    _stub_issue_edit_env(monkeypatch, tmp_path, client)

    code = cli.main(
        [
            "issue",
            "edit",
            "example/demo#7",
            "--section",
            "Outcome=Export succeeds on Monday.",
            "--clear-field",
            "Severity",
            "--if-version",
            "1",
        ]
    )
    assert code == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    result = json.loads(captured.out)
    assert result["changed_keys"] == ["body"]
    assert result["version"] == 2

    after = client.issues["/repos/example/demo/issues/7"]
    assert after["title"] == before["title"]
    assert after["type"] == before["type"]
    assert after["labels"] == before["labels"]
    assert after["assignees"] == before["assignees"]
    assert after["version"] == 2
    assert after["body"] == (
        "## Outcome\n\n"
        "Export succeeds on Monday.\n\n"
        "## Context\n\n"
        "Keep this context.\n\n"
        '```json tbhbdev-record\n{\n  "version": 1,\n  "values": {\n'
        '    "Priority": "P1"\n  }\n}\n```\n'
    )


def test_edit_updates_supplied_title_labels_assignees_and_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = _FakeIssueClient({"/repos/example/demo/issues/7": _defect_fixture()})
    _stub_issue_edit_env(monkeypatch, tmp_path, client)

    code = cli.main(
        [
            "issue",
            "edit",
            "example/demo#7",
            "--title",
            "Updated title",
            "--label",
            "area:cli",
            "--clear-assignees",
            "--field",
            "Severity=SEV1",
        ]
    )
    assert code == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    after = client.issues["/repos/example/demo/issues/7"]
    assert after["title"] == "Updated title"
    assert after["labels"] == ["area:cli"]
    assert after["assignees"] == []
    assert '"Severity": "SEV1"' in str(after["body"])
    assert '"Priority": "P1"' in str(after["body"])


def test_edit_dry_run_reports_changed_keys_and_proposed_version(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = _defect_fixture()
    client = _FakeIssueClient(
        {"/repos/example/demo/issues/7": json.loads(json.dumps(before))}
    )
    _stub_issue_edit_env(monkeypatch, tmp_path, client)

    code = cli.main(
        [
            "issue",
            "edit",
            "example/demo#7",
            "--title",
            "Dry run title",
            "--clear-field",
            "Severity",
            "--dry-run",
        ]
    )
    assert code == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    result = json.loads(captured.out)
    assert result["dry_run"] is True
    assert result["changed_keys"] == ["body", "title"]
    assert result["proposed_version"] == 2
    assert not any(method == "PATCH" for method, _, _ in client.calls)
    assert client.issues["/repos/example/demo/issues/7"] == before


@pytest.mark.parametrize(
    ("extra_args", "parent"),
    [
        (["--type", "UnknownType"], None),
        (["--type", "Feature"], None),
        (["--type", "Feature"], {"type": {"name": "Task"}}),
        (["--type", "Task"], {"type": {"name": "Epic"}}),
    ],
)
def test_edit_refuses_invalid_type_and_parent_before_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    extra_args: list[str],
    parent: dict[str, object] | None,
) -> None:
    before = _defect_fixture()
    if parent is not None:
        before["parent_issue_url"] = (
            "https://api.github.com/repos/example/demo/issues/2"
        )
    issues: dict[str, dict[str, object]] = {
        "/repos/example/demo/issues/7": json.loads(json.dumps(before)),
    }
    if parent is not None:
        issues["/repos/example/demo/issues/2"] = parent
    client = _FakeIssueClient(issues)
    _stub_issue_edit_env(monkeypatch, tmp_path, client)

    code = cli.main(["issue", "edit", "example/demo#7", *extra_args])
    assert code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() != ""
    assert not any(method == "PATCH" for method, _, _ in client.calls)
    assert client.issues["/repos/example/demo/issues/7"] == before


def test_edit_refuses_stale_revision_and_concurrent_writer_race(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = _defect_fixture()
    client = _FakeIssueClient(
        {"/repos/example/demo/issues/7": json.loads(json.dumps(before))}
    )
    _stub_issue_edit_env(monkeypatch, tmp_path, client)

    # Stale --if-version
    code = cli.main(
        [
            "issue",
            "edit",
            "example/demo#7",
            "--title",
            "Stale",
            "--if-version",
            "99",
        ]
    )
    assert code == 1
    assert capsys.readouterr().out == ""
    assert not any(method == "PATCH" for method, _, _ in client.calls)
    assert client.issues["/repos/example/demo/issues/7"] == before

    # Concurrent second writer mutates the issue between initial GET and pre-send GET
    get_count = 0

    def race_second_writer(path: str, store: dict[str, dict[str, object]]) -> None:
        nonlocal get_count
        if path != "/repos/example/demo/issues/7":
            return
        get_count += 1
        if get_count == 2:
            store[path]["title"] = "Second writer won"
            store[path]["version"] = 2

    racing_client = _FakeIssueClient(
        {"/repos/example/demo/issues/7": json.loads(json.dumps(before))},
        on_get=race_second_writer,
    )
    _stub_issue_edit_env(monkeypatch, tmp_path, racing_client)

    code = cli.main(
        [
            "issue",
            "edit",
            "example/demo#7",
            "--title",
            "First writer",
            "--if-version",
            "1",
        ]
    )
    assert code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "stale revision" in captured.err or "conflict" in captured.err
    assert not any(method == "PATCH" for method, _, _ in racing_client.calls)
    assert (
        racing_client.issues["/repos/example/demo/issues/7"]["title"]
        == "Second writer won"
    )
    assert racing_client.issues["/repos/example/demo/issues/7"]["version"] == 2


@pytest.mark.parametrize(
    "argv",
    [
        ["issue", "edit", "not-a-ref", "--title", "X"],
        ["issue", "edit", "example/demo#7", "--label", "a", "--clear-labels"],
        ["issue", "edit", "example/demo#7", "--assignee", "a", "--clear-assignees"],
        ["issue", "edit", "example/demo#7", "--field", "Severity"],
        ["issue", "edit", "example/demo#7", "--section", "Outcome"],
    ],
)
def test_edit_usage_errors(capsys: pytest.CaptureFixture[str], argv: list[str]) -> None:
    assert cli.main(argv) == 64
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() != ""
