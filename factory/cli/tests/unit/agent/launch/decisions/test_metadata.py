"""Check the wire shape and defaults of a local run record."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from tbhbdev.agent.decisions.limits import AdmissionReading
from tbhbdev.agent.launch.decisions.metadata import (
    Run,
    check_name,
    parse_record,
    record_fields,
)
from tbhbdev.agent.model import Invalid
from tbhbdev.testing.builders.agent import LINUX, MACOS, settings
from tbhbdev.testing.builders.driver_run import BUILD


@pytest.mark.parametrize("name", ["sample", "1", "A-z_0", "a" * 64])
def test_name(name: str) -> None:
    assert check_name(name) is None


@pytest.mark.parametrize("name", ["", "../bad", "a b", "a" * 65])
def test_bad_name(name: str) -> None:
    with pytest.raises(Invalid, match=r"run name .* must match"):
        check_name(name)


@pytest.mark.parametrize("older_record", [False, True])
@pytest.mark.parametrize("pressure", [None, 2.5])
def test_record(older_record: bool, pressure: float | None) -> None:
    expected = Run(
        "sample",
        LINUX,
        BUILD,
        "today",
        "owner",
    )
    expected.run_id = "01890a5d-ac96-774b-bcce-b302099a8057"
    expected.run_slug = "sample-099a8057"
    expected.launched_by = ("tools", "session-1")
    expected.ignore_limits = True
    expected.admission = AdmissionReading(1.25, 8, 12_582_912, pressure, 1, 3)
    fields = record_fields(expected)
    assert fields["cleaning"] is False
    assert fields["run_name"] == "sample"
    if older_record:
        fields["cleaning"] = True
        for name in (
            "run_id",
            "run_name",
            "run_slug",
            "launcher",
            "launcher_session",
            "ignore_limits",
            "admission",
        ):
            del fields[name]
    saved = parse_record(settings(), "sample", json.dumps(fields))
    assert saved.host == expected.host
    assert saved.request == expected.request
    assert saved.started == expected.started
    assert saved.owner == expected.owner
    assert saved.run_id == (None if older_record else expected.run_id)
    assert saved.run_slug == (None if older_record else expected.run_slug)
    assert saved.launched_by == ((None, None) if older_record else expected.launched_by)
    assert saved.ignore_limits is (not older_record)
    assert saved.admission == (None if older_record else expected.admission)


@pytest.mark.parametrize("field", ["load", "cpus"])
def test_invalid_admission_reading_fails_parse(field: str) -> None:
    fields = record_fields(Run("sample", LINUX, BUILD, "today", "owner"))
    fields["admission"] = {
        **AdmissionReading(1.0, 8, 1000, None, 0, 0).to_dict(),
        field: "bad",
    }
    with pytest.raises(TypeError, match="admission"):
        parse_record(settings(), "sample", json.dumps(fields))


ENDED = datetime(2026, 11, 28, 9, 30, tzinfo=UTC)


def test_record_of_a_run_still_going_has_no_end_fields() -> None:
    fields = record_fields(Run("sample", LINUX, BUILD, "today", "owner"))
    assert "ended_at" not in fields
    assert "exit_code" not in fields
    assert parse_record(settings(), "sample", json.dumps(fields)).ended is None


@pytest.mark.parametrize("code", [0, 3])
def test_record_of_an_ended_run_has_the_end_time_in_utc_and_exit_code(
    code: int,
) -> None:
    run = Run("sample", LINUX, BUILD, "today", "owner")
    run.ended = (ENDED.astimezone(timezone(timedelta(hours=2))), code)
    fields = record_fields(run)
    assert fields["ended_at"] == "2026-11-28T09:30:00+00:00"
    assert fields["exit_code"] == code
    saved = parse_record(settings(), "sample", json.dumps(fields))
    assert saved.ended == (ENDED, code)


def test_record_of_a_cleaned_run_keeps_its_earlier_fields() -> None:
    before = set(record_fields(Run("sample", LINUX, BUILD, "today", "owner")))
    run = Run("sample", LINUX, BUILD, "today", "owner")
    run.ended = (ENDED, 0)
    fields = record_fields(run)
    assert set(fields) == before | {"ended_at", "exit_code"}
    assert fields["cleaning"] is False


def test_run_record_loads_after_host_block_removed() -> None:
    fields = record_fields(Run("sample", LINUX, BUILD, "today", "owner"))
    kept = replace(settings(), hosts=(MACOS,))
    loaded = parse_record(kept, "sample", json.dumps(fields))
    assert loaded.host.name == LINUX.name
    assert loaded.host.account == BUILD.account
    assert loaded.request == BUILD


def test_run_record_of_a_disabled_host_still_loads() -> None:
    disabled = replace(LINUX, max_concurrent_runs=0)
    fields = record_fields(Run("sample", disabled, BUILD, "today", "owner"))
    kept = replace(settings(), hosts=(disabled,))
    assert parse_record(kept, "sample", json.dumps(fields)).host == disabled
