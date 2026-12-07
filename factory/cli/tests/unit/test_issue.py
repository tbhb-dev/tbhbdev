import io
import json
import shlex
import sqlite3
import uuid
from hashlib import sha256
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cli, issue_import

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("verb", ["link", "link-sub", "unlink-sub", "block", "unblock"])
def test_relationship_help_names_the_command(
    verb: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["issue", verb, "--help"])

    assert exc.value.code == 0
    assert capsys.readouterr().out.startswith(f"usage: tbhbdev issue {verb} ")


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

### nested
type: Feature
title: Daily report delivery
parent: orphan
criteria:
- One criterion
- Another criterion

### orphan
type: Feature
title: Daily report digest
criteria:
- One criterion
- Another criterion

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
        "Refused nested: Feature requires a parent of type Epic (count 1)",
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
        "Warning nested: title shape",
        "Warning orphan: title shape",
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
    monkeypatch.setattr("tbhbdev.issue.GitHubClient", Client)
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
            shlex.split("update 1 --title Updated --request-id req-1 --if-version 1"),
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
        ("update", "malformed", ["update", "1", "--request-id", "req-4"], 64),
        (
            "comment",
            "good",
            shlex.split(
                'comment 1 --body "Looks good" --request-id req-2 --if-version 1'
            ),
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
    ("argv", "version"),
    [
        (["update", "1", "--title", "Dry"], "1"),
        (["comment", "1", "--body", "Dry comment"], "1"),
        (["reopen", "2"], "2"),
    ],
)
def test_write_dry_run_leaves_issue_untouched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    version: str,
) -> None:
    store = tmp_path / "issues.json"
    _write_issue_store(store)
    before = store.read_text(encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(store))

    flags = ["--dry-run", "--request-id", "dry", "--if-version", version]
    command = ["issue", *argv, *flags]
    assert cli.main(command) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() != ""
    assert captured.err == ""
    assert store.read_text(encoding="utf-8") == before


def test_write_to_an_unwritable_store_is_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = tmp_path / "issues.json"
    _write_issue_store(store)
    before = store.read_text(encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(store))
    monkeypatch.setattr(store.__class__, "write_text", _refuse_write)

    assert cli.main(["issue", "reopen", "2"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("tbhbdev")
    assert store.read_text(encoding="utf-8") == before


def _refuse_write(*_args: object, **_kwargs: object) -> int:
    raise PermissionError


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


def test_local_comment_rejects_work_note_flags(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        cli.main(["issue", "comment", "7", "--body", "Note", "--kind", "update"]) == 64
    )
    assert "work notes require a live issue reference" in capsys.readouterr().err


def test_record_audit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def rec(vals: object) -> str:
        raw = json.dumps({"version": 1, "values": vals})
        return f"## Outcome\n\n```json tbhbdev-record\n{raw}\n```\n"

    v1: dict[str, object] = {"needs": ["s"], "origin": "o"}
    v1 |= {"destination": "r", "body": "b", "blocked_by_unlinked": ["x"]}
    v1 |= {"stack_reason": "w", "stack_on": "i0"}
    d, v5 = {"destination": "r"}, {"origin": "x", "body": "y"}
    v2, b2 = {"destination": "r", "stack_on": "i1"}, rec(d)
    rows: list[dict[str, object]] = [
        {"id": "1", "state": "open", "imported": True, "vault": v1, "body": ""},
        {"id": "2", "state": "open", "imported": True, "vault": v2, "body": b2},
        {"id": "3", "state": "closed", "imported": True, "vault": d},
        {"id": "4", "state": "open", "imported": False, "vault": d},
        {"id": "5", "state": "open", "imported": True, "vault": v5},
    ]
    source = tmp_path / "snapshot.json"
    source.write_text(json.dumps({"issues": rows}), encoding="utf-8")
    assert cli.main(["issue", "record-audit", str(source)]) == 1
    out, err = capsys.readouterr()
    assert err == ""
    assert out.splitlines() == [
        "1: needs, destination, blocked_by_unlinked, stack_reason, stack_on",
        "2: stack_on",
    ]
    rows[0]["body"] = rec({k: v for k, v in v1.items() if k not in {"origin", "body"}})
    rows[1]["body"] = rec(v2)
    source.write_text(json.dumps({"issues": rows}), encoding="utf-8")
    assert cli.main(["issue", "record-audit", str(source)]) == 0
    assert capsys.readouterr() == ("", "")
    assert cli.main(["issue", "record-audit", str(tmp_path / "m.json")]) == 2
    assert "cannot read issue records:" in capsys.readouterr().err


def _seed_decision_snapshot(
    db: Path,
    issues: list[dict[str, object]],
    *,
    repo: str = "tbhb-dev/alpha",
    published_at: str = "2026-08-01T12:00:00+00:00",
) -> None:
    scope_key = sha256(json.dumps(["default", [repo]]).encode("utf-8")).hexdigest()
    with sqlite3.connect(db) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS snapshot_meta (
                id INTEGER PRIMARY KEY CHECK (id = 1), scope_key TEXT NOT NULL,
                credential TEXT NOT NULL, access_set_json TEXT NOT NULL,
                published_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS snapshot_rows (
                kind TEXT NOT NULL, row_key TEXT NOT NULL,
                row_json TEXT NOT NULL, PRIMARY KEY (kind, row_key)
            );
            CREATE TABLE IF NOT EXISTS snapshot_revoked (credential TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS snapshot_pins (snapshot_id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS snapshot_pin_rows (
                snapshot_id TEXT NOT NULL, kind TEXT NOT NULL,
                row_key TEXT NOT NULL, row_json TEXT NOT NULL,
                PRIMARY KEY (snapshot_id, kind, row_key)
            );
            """
        )
        conn.execute(
            "INSERT OR REPLACE INTO snapshot_meta VALUES (1, ?, ?, ?, ?)",
            (scope_key, "default", json.dumps([repo]), published_at),
        )
        conn.execute("DELETE FROM snapshot_rows")
        for row in issues:
            conn.execute(
                "INSERT INTO snapshot_rows VALUES (?, ?, ?)",
                ("issue", str(row["address"]), json.dumps(row)),
            )


def _decision_row(number: int, title: str, **opts: object) -> dict[str, object]:
    decided = str(opts.get("decided", "2026-01-01"))
    fields: dict[str, object] = {
        "ID": str(uuid.UUID(int=number, version=7)),
        "Decider": opts.get("duty", "operator"),
        "Basis": opts.get("basis", "operator_decision"),
        "Decided": decided,
        "Scope": opts.get("scope", []),
    }
    for key in ("superseded_by", "superseded_at", "amends", "amended_by"):
        if opts.get(key) is not None:
            fields[key] = opts[key]
    return {
        "address": f"tbhb-dev/alpha#{number}",
        "repo": "tbhb-dev/alpha",
        "number": number,
        "node_id": f"ISSUE_{number}",
        "title": title,
        "state": opts.get("state", "closed"),
        "type": "Decision",
        "body": opts.get("body", "Decision body"),
        "fields": fields,
        "labels": ["adr"],
        "comments": [{"id": f"C_{number}", "body": "Note", "updatedAt": decided}],
        "graph": {
            "parent": None,
            "sub_issues": [],
            "blocked_by": opts.get("blocked_by", []),
        },
        "updated_at": f"{decided}T00:00:00Z",
    }


def test_decision_read_verbs_return_duty_basis_validity_links_age_and_history(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = tmp_path / "snap.sqlite3"
    r1 = _decision_row(
        1,
        "Use SQLite FTS5 for search",
        state="closed",
        duty="operator",
        basis="operator_decision",
        scope=["cli", "search"],
    )
    _seed_decision_snapshot(db, [r1])
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(db))

    for argv in (
        ["issue", "show", "tbhb-dev/alpha#1", "--snapshot", "--json"],
        ["issue", "view", "tbhb-dev/alpha#1", "--snapshot", "--json"],
        ["issue", "list", "--repo", "tbhb-dev/alpha", "--snapshot", "--json"],
        ["issue", "search", "SQLite", "--repo", "tbhb-dev/alpha", "--json"],
    ):
        assert cli.main(argv) == 0
        payload = json.loads(capsys.readouterr().out)
        item = (
            payload["issue"]
            if "issue" in payload
            else (payload["issues"] if "issues" in payload else payload["matches"])[0]
        )
        assert item["actual_duty"] == "operator"
        assert item["authority"] == "operator"
        assert item["basis"] == "operator_decision"
        assert item["validity"] == "valid"
        assert item["issue_state"] == "closed"
        assert isinstance(item["visible_links"], dict)
        assert isinstance(payload["index_age"], (int, float))
        assert "history" not in item

    assert (
        cli.main(
            [
                "issue",
                "search",
                "SQLite",
                "--repo",
                "tbhb-dev/alpha",
                "--history",
                "--json",
            ]
        )
        == 0
    )
    with_history = json.loads(capsys.readouterr().out)["matches"][0]
    assert isinstance(with_history["history"], list)
    assert len(with_history["history"]) >= 1


def test_decision_precedent_at_two_dates_and_inaccessible_successor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = tmp_path / "snap.sqlite3"
    r1 = _decision_row(
        1,
        "Deploy rule v1",
        decided="2026-01-01",
        scope=["deploy", "cli"],
        superseded_by="tbhb-dev/alpha#2",
        superseded_at="2026-06-01",
    )
    r2 = _decision_row(
        2,
        "Deploy rule v2",
        decided="2026-06-01",
        scope=["deploy"],
        amended_by=["tbhb-dev/alpha#3"],
    )
    r3 = _decision_row(
        3,
        "Deploy rule v2 amendment",
        decided="2026-07-01",
        scope=["deploy"],
        amends="tbhb-dev/alpha#2",
    )
    r4 = _decision_row(
        4,
        "Global empty scope rule",
        decided="2026-01-01",
        scope=[],
        superseded_by="tbhb-dev/private#99",
        superseded_at="2026-06-01",
    )
    _seed_decision_snapshot(db, [r1, r2, r3, r4])
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(db))

    # Date 1: before supersession (2026-03-01)
    assert (
        cli.main(
            [
                "issue",
                "precedent",
                "--repo",
                "tbhb-dev/alpha",
                "--scope",
                "deploy",
                "--date",
                "2026-03-01",
                "--json",
            ]
        )
        == 0
    )
    early = json.loads(capsys.readouterr().out)
    early_addrs = {m["address"]: m for m in early["matches"]}
    assert set(early_addrs) == {"tbhb-dev/alpha#1", "tbhb-dev/alpha#4"}
    assert early_addrs["tbhb-dev/alpha#1"]["validity"] == "valid"
    assert early_addrs["tbhb-dev/alpha#4"]["validity"] == "valid"
    assert early_addrs["tbhb-dev/alpha#4"]["authority"] == "operator"

    # Date 2: after supersession and amendment (2026-08-01)
    assert (
        cli.main(
            [
                "issue",
                "precedent",
                "--repo",
                "tbhb-dev/alpha",
                "--scope",
                "deploy",
                "--date",
                "2026-08-01",
                "--json",
            ]
        )
        == 0
    )
    late = json.loads(capsys.readouterr().out)
    late_addrs = {m["address"]: m for m in late["matches"]}
    assert "tbhb-dev/alpha#2" in late_addrs
    assert "tbhb-dev/alpha#3" in late_addrs
    assert "tbhb-dev/alpha#1" not in late_addrs
    assert late_addrs["tbhb-dev/alpha#4"]["validity"] == "superseded"
    assert late_addrs["tbhb-dev/alpha#4"]["authority"] == "unknown"
    assert "tbhb-dev/private#99" in late_addrs["tbhb-dev/alpha#4"]["missing_endpoints"]


def test_decision_precedent_caps_at_ten_and_explicit_zero_matches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = tmp_path / "snap.sqlite3"
    rows = [_decision_row(i, f"Policy ruling {i}", scope=["ops"]) for i in range(1, 15)]
    _seed_decision_snapshot(db, rows)
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(db))

    assert (
        cli.main(
            [
                "issue",
                "precedent",
                "--repo",
                "tbhb-dev/alpha",
                "--scope",
                "ops",
                "--json",
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert len(out["matches"]) == 10

    assert (
        cli.main(
            [
                "issue",
                "search",
                "nonexistent-term-xyz",
                "--repo",
                "tbhb-dev/alpha",
                "--json",
            ]
        )
        == 0
    )
    empty_json = json.loads(capsys.readouterr().out)
    assert empty_json["matches"] == []
    assert empty_json["count"] == 0

    assert (
        cli.main(
            ["issue", "search", "nonexistent-term-xyz", "--repo", "tbhb-dev/alpha"]
        )
        == 0
    )
    assert "(no matches)" in capsys.readouterr().out


@pytest.mark.parametrize(
    "case",
    [
        ("operator", "operator_decision", "operator"),
        ("operator", "operator_channel", "operator"),
        ("operator", "pre_authorization", "operator"),
        ("operator", "reserved_matter", "operator"),
        ("operator", "constitution", "operator"),
        ("operator", "relay", "search_lead"),
        ("operator", "quoted", "search_lead"),
        ("operator", "issue_text", "search_lead"),
        ("operator", "undocumented_claim", "unknown"),
        ("operator", "", "unknown"),
    ],
)
def test_decision_operator_bases_and_relay_search_lead(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, str],
) -> None:
    duty, basis, expected_authority = case
    db = tmp_path / "snap.sqlite3"
    row = _decision_row(1, "Authority check", duty=duty, basis=basis)
    _seed_decision_snapshot(db, [row])
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(db))

    assert cli.main(["issue", "show", "tbhb-dev/alpha#1", "--snapshot", "--json"]) == 0
    item = json.loads(capsys.readouterr().out)["issue"]
    assert item["authority"] == expected_authority


def test_decision_missing_endpoint_makes_authority_unknown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = tmp_path / "snap.sqlite3"
    row = _decision_row(
        1,
        "Restricted link check",
        duty="operator",
        basis="operator_decision",
        blocked_by=["restricted"],
    )
    _seed_decision_snapshot(db, [row])
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(db))

    assert cli.main(["issue", "view", "tbhb-dev/alpha#1", "--snapshot", "--json"]) == 0
    item = json.loads(capsys.readouterr().out)["issue"]
    assert item["authority"] == "unknown"
    assert item["missing_endpoints"] == ["restricted"]
