"""Check the wire shape and defaults of a local run record."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from tbhbdev.agent.decisions.limits import AdmissionReading
from tbhbdev.agent.launch.decisions.metadata import (
    Outcome,
    Run,
    TerminalReceipt,
    check_name,
    parse_record,
    receipt_fields,
    receipt_from_dict,
    receipt_from_host,
    record_fields,
    reduce_receipts,
    upgrades_receipt,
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
        ("today", "01890a5d-ac96-774b-bcce-b302099a8057"),
        "owner",
    )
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
    assert saved.launch_profile is None
    assert saved.overrides == ()


def test_record_persists_launch_profile_and_overrides() -> None:
    run = Run("sample", LINUX, BUILD, "today", "owner")
    run.launch_profile = "design-review"
    run.overrides = ("model", "effort")
    fields = record_fields(run)
    assert fields["launch_profile"] == "design-review"
    assert fields["overrides"] == ["model", "effort"]
    parsed = parse_record(settings(), "sample", json.dumps(fields))
    assert (parsed.launch_profile, parsed.overrides) == (
        "design-review",
        ("model", "effort"),
    )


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


T0_S, END_S = "2026-11-28T09:00:00+00:00", ENDED.isoformat()
M30, R = timedelta(minutes=30), TerminalReceipt


def test_run_id_and_started_are_immutable() -> None:
    run = Run("sample", LINUX, BUILD, (T0_S, "r1"), "owner")
    with pytest.raises(AttributeError):
        run.run_id = "other"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        run.started = "other"  # type: ignore[misc]


def test_receipt_round_trip() -> None:
    tz2 = timezone(timedelta(hours=2))
    for outcome, code, cause in ((Outcome.SUCCESS, 0, "ok"), (Outcome.FAILURE, 7, "x")):
        fields = receipt_fields(R("r1", ENDED.astimezone(tz2), outcome, cause, code))
        assert fields["ended_at"] == "2026-11-28T09:30:00+00:00"
        assert receipt_from_dict(fields) == R("r1", ENDED, outcome, cause, code)


def test_unknown_and_invalid_receipts() -> None:
    fields, parse = receipt_fields, receipt_from_dict
    assert fields(R("r1", ENDED, Outcome.UNKNOWN, "lost", 137))["ended_at"] is None
    assert parse(
        {"run_id": "r1", "ended_at": END_S, "outcome": "unknown", "cause": "lost"}
    ) == R("r1", None, Outcome.UNKNOWN, "lost")
    for bad in (
        {"run_id": "", "outcome": "success", "ended_at": END_S},
        {"run_id": "   ", "outcome": "success", "ended_at": END_S, "cause": "ok"},
        {"run_id": "r1", "outcome": "success", "ended_at": None, "cause": "ok"},
        {"run_id": "r1", "outcome": "failure", "ended_at": END_S, "cause": None},
        {"run_id": "r1", "outcome": "failure", "ended_at": END_S, "cause": "   "},
        {
            "run_id": "r1",
            "outcome": "success",
            "ended_at": "2026-11-28T09:30:00",
            "cause": "ok",
        },
    ):
        with pytest.raises(ValueError, match="terminal receipt requires"):
            parse(dict[str, object](bad))


def test_reduce_receipts_and_elapsed() -> None:
    ok = R("r1", ENDED, Outcome.SUCCESS, "ok", 0)
    late = R("r1", ENDED + M30, Outcome.FAILURE, "x", 1)
    missing = R("r2", None, Outcome.UNKNOWN, "lost")
    unk = R("r2", None, Outcome.UNKNOWN, "lost", 137)
    upg = R("r2", ENDED, Outcome.FAILURE, "exit 7", 7)
    up = upgrades_receipt
    assert (up(missing, unk), up(unk, missing), up(ok, unk)) == (True, False, False)
    assert not up(unk, R("r2", None, Outcome.UNKNOWN, "lost", 99))
    rows = (ok, late, missing, unk, unk, upg, R("r1", None, Outcome.UNKNOWN, "x"))
    lines = "\n".join(["", *(json.dumps(receipt_fields(r)) for r in rows)])
    assert reduce_receipts(lines) == {"r1": ok, "r2": upg}
    only_unk = "\n".join(json.dumps(receipt_fields(r)) for r in (missing, unk))
    assert reduce_receipts(only_unk) == {"r2": unk}

    run, done, legacy = (Run("sample", LINUX, BUILD, T0_S, "owner") for _ in range(3))
    assert (run.terminal_outcome, run.elapsed) == (Outcome.UNKNOWN, None)
    run.receipt, done.receipt, legacy.ended = unk, ok, (ENDED, 2)
    assert (run.terminal_outcome, run.elapsed) == (Outcome.UNKNOWN, None)
    assert (done.terminal_outcome, done.elapsed) == (Outcome.SUCCESS, M30)
    assert (legacy.terminal_outcome, legacy.elapsed) == (Outcome.FAILURE, M30)


def test_receipt_from_host_cases() -> None:
    ok = R("r1", ENDED, Outcome.SUCCESS, "ok", 0)
    raw = json.dumps(receipt_fields(ok))
    assert receipt_from_host("r1", raw, exit_code=0, session=False) == ok
    unk = R("r1", None, Outcome.UNKNOWN, "lost", 1)
    naive = json.dumps(
        {
            "ended_at": "2026-11-28T09:30:00",
            "outcome": "success",
            "cause": "ok",
            "exit_code": 1,
        }
    )
    blank_cause = json.dumps(
        {
            "ended_at": END_S,
            "outcome": "failure",
            "cause": "   ",
            "exit_code": 1,
        }
    )
    for bad_raw in ("{bad", "[]", naive, blank_cause):
        assert receipt_from_host("r1", bad_raw, exit_code=1, session=False) == unk
    assert receipt_from_host("r1", "", exit_code=None, session=True) is None
    lost = R("r1", None, Outcome.UNKNOWN, "lost", 137)
    assert receipt_from_host("r1", "", exit_code=137, session=False) == lost
