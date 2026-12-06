lazy from pathlib import Path

import pytest

from tbhbdev.self_improve import records

NOW = "2026-12-01T00:00:00Z"
LATER = "2026-12-02T00:00:00Z"
SIGNAL: records.Signal = {"trigger": "repeated-failure", "subject": "lint", "count": 3}


def test_open_candidate_has_every_field() -> None:
    record = records.open_candidate(SIGNAL, NOW)
    assert record == {
        "id": "repeated-failure-lint",
        "trigger": "repeated-failure",
        "subject": "lint",
        "state": "candidate",
        "opened_at": NOW,
        "updated_at": NOW,
        "evidence": 3,
    }
    assert tuple(record) == records.FIELDS


def test_fires_only_at_the_trigger_threshold() -> None:
    below: records.Signal = {**SIGNAL, "count": 2}
    assert records.fires(SIGNAL)
    assert not records.fires(below)


def test_unknown_trigger_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown trigger"):
        records.fires({**SIGNAL, "trigger": "vibes"})


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("candidate", "withdrawn"),
        ("withdrawn", "candidate"),
    ],
)
def test_move_follows_a_row(start: str, end: str) -> None:
    record = records.open_candidate(SIGNAL, NOW)
    record["state"] = start
    moved = records.move(record, end, LATER)
    assert moved["state"] == end
    assert moved["updated_at"] == LATER
    assert moved["opened_at"] == NOW


def test_move_outside_the_rows_is_refused() -> None:
    record = records.open_candidate(SIGNAL, NOW)
    with pytest.raises(ValueError, match="no row candidate -> candidate"):
        records.move(record, "candidate", LATER)


def test_record_round_trips_through_a_directory(tmp_path: Path) -> None:
    record = records.open_candidate(SIGNAL, NOW)
    records.save(tmp_path, record)
    assert records.load(tmp_path) == [record]
    assert (tmp_path / "repeated-failure-lint.json").is_file()


def test_id_slugs_the_subject() -> None:
    signal: records.Signal = {**SIGNAL, "subject": "//factory/cli:Lint"}
    assert records.open_candidate(signal, NOW)["id"] == (
        "repeated-failure-factory-cli-lint"
    )
