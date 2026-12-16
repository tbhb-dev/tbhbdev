"""Exercise the cutover report on small loop and workflow extracts."""

import json
from typing import TYPE_CHECKING, cast
lazy from pathlib import Path

from tbhbdev.cutover import command

if TYPE_CHECKING:
    import pytest

    from tbhbdev.support.json import JSON

DAY = 86400
PASSES = ["admitted", "reviewed", "checked", "merged", "ended"]
REPO = "o/r"


def row(kind: str, **fields: object) -> str:
    return json.dumps({"kind": kind, **fields})


def extract(source: str, n: int, *, at: int | None = None) -> str:
    return row(
        "extract",
        source=source,
        workflow=f"{source}-wf-{n}",
        run=f"{source}-run-{n}",
        event=f"{source}-ev-{n}",
        repo=REPO,
        issue=str(n),
        branch=f"agent/b{n}",
        sha=f"sha{n}",
        at=at if at is not None else n * 100,
        links=PASSES,
    )


def ended(source: str, n: int) -> str:
    return row(
        "pr_ended",
        run=f"{source}-run-{n}",
        event=f"{source}-end-{n}",
        at=n * 100 + 50,
    )


def run(tmp_path: Path, lines: list[str], capsys: pytest.CaptureFixture[str]) -> JSON:
    path = tmp_path / "evidence.jsonl"
    path.write_text("\n".join(lines) + "\n")
    assert command.main([str(path)], "cutover-report") == 0
    return cast("JSON", json.loads(capsys.readouterr().out))


def pick(report: JSON, *path: str) -> object:
    node: object = report
    for name in path:
        node = cast("JSON", node)[name]
    return node


def both(n: int, *, at: int | None = None) -> list[str]:
    return [extract(s, n, at=at) for s in ("loop", "workflow")]


def receipts(n: int) -> list[str]:
    return [ended(s, n) for s in ("loop", "workflow")]


def test_replaying_twice_gives_identical_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = [line for n in range(1, 13) for line in (*both(n), *receipts(n))]
    path = tmp_path / "evidence.jsonl"
    path.write_text("\n".join(lines) + "\n")
    outputs = []
    for files in ([path], [path]):
        assert command.main([str(f) for f in files], "cutover-report") == 0
        outputs.append(capsys.readouterr().out)
    assert outputs[0] == outputs[1]
    report = cast("JSON", json.loads(outputs[0]))
    assert pick(report, "merge_keys", "matched") == 12
    assert len(cast("list[JSON]", pick(report, "replay", "admissions"))) == 10
    assert pick(report, "replay", "identical") is True
    assert pick(report, "replay", "runs") == 2


def test_duplicate_workflow_run_and_event_ids_count_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = [
        *both(1),
        extract("loop", 2).replace("loop-wf-2", "loop-wf-1"),
        extract("loop", 3).replace("loop-run-3", "loop-run-1"),
        extract("loop", 4).replace("loop-ev-4", "loop-ev-1"),
        ended("loop", 1),
        ended("loop", 1),
    ]
    report = run(tmp_path, lines, capsys)
    assert pick(report, "duplicates") == {
        "event": 1,
        "pr_ended": 1,
        "run": 1,
        "workflow": 1,
    }
    assert pick(report, "merge_keys", "matched") == 1


def test_merge_keys_must_match_in_full_and_within_24_hours(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = [
        *both(1),
        extract("loop", 2),
        extract("workflow", 2).replace("sha2", "other"),
        extract("loop", 3, at=0),
        extract("workflow", 3, at=DAY + 1),
    ]
    report = run(tmp_path, lines, capsys)
    assert pick(report, "merge_keys", "matched") == 1
    assert pick(report, "merge_keys", "outside_24h") == 1
    assert len(cast("list[str]", pick(report, "merge_keys", "one_source_only"))) == 2


def test_a_missing_link_withholds_credit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    short = extract("workflow", 2).replace('"checked", ', "")
    lines = [*both(1), *receipts(1), extract("loop", 2), short, *receipts(2)]
    report = run(tmp_path, lines, capsys)
    rows = cast("list[JSON]", pick(report, "replay", "admissions"))
    assert [(r["credit"], r["missing"]) for r in rows] == [(1, []), (0, ["checked"])]


def test_ended_without_a_terminal_receipt_withholds_credit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = [
        *both(1),
        *receipts(1),
        *both(2),
        ended("loop", 2),
        *both(3),
    ]
    report = run(tmp_path, lines, capsys)
    rows = cast("list[JSON]", pick(report, "replay", "admissions"))
    assert [(r["credit"], r["missing"]) for r in rows] == [
        (1, []),
        (0, ["ended"]),
        (0, ["ended"]),
    ]


def test_a_bad_record_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text('{"kind": "extract"}\n')
    assert command.main([str(path)], "cutover-report") == 2
    assert "bad.jsonl:1: bad record" in capsys.readouterr().err


def test_an_unknown_source_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "odd.jsonl"
    path.write_text(extract("other", 1) + "\n")
    assert command.main([str(path)], "cutover-report") == 2


def test_blank_lines_are_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = [*both(1), ""]
    report = run(tmp_path, lines, capsys)
    assert pick(report, "merge_keys", "matched") == 1
