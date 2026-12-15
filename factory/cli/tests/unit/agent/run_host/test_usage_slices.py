"""A run's provider usage is cut at each account reset and never overstated."""

# gazelle:include_pytest_conftest false

import json

from tbhbdev.agent.run_host import usage_slices
from tbhbdev.agent.run_host.usage_slices import Window

DAY = 86_400.0
FIRST = Window(start=0.0, end=DAY, allowance=1000)
SECOND = Window(start=DAY, end=2 * DAY, allowance=1500)
UNMEASURED = usage_slices.Slice(
    run_id="run-6",
    account="acct",
    units=None,
    allowance=None,
    reset_start=None,
    reset_end=None,
    basis="unmeasured",
)


def test_a_run_inside_one_window_is_one_measured_slice() -> None:
    (only,) = usage_slices.collect(
        "run-1", "acct", (100.0, 200.0), charged=40, windows=(FIRST, SECOND)
    )

    assert only == usage_slices.Slice(
        run_id="run-1",
        account="acct",
        units=40,
        allowance=1000,
        reset_start=0.0,
        reset_end=DAY,
        basis="measured",
    )


def test_a_run_crossing_a_reset_splits_there_and_the_totals_reconcile() -> None:
    # Three quarters of the run falls before the reset.
    slices = usage_slices.collect(
        "run-2",
        "acct",
        (DAY - 300.0, DAY + 100.0),
        charged=101,
        windows=(FIRST, SECOND),
    )

    before, after = slices
    assert (before.reset_end, after.reset_start) == (DAY, DAY)
    assert (before.allowance, after.allowance) == (1000, 1500)
    assert (before.units, after.units) == (76, 25)
    assert sum(item.units or 0 for item in slices) == 101


def test_split_reconciles_large_integer_charges() -> None:
    total = 10**18 + 123
    before, after = usage_slices.collect(
        "run-2", "acct", (DAY - 100, DAY + 100), charged=total, windows=(FIRST, SECOND)
    )

    assert (before.units, after.units) == (total // 2 + 1, total // 2)


def test_split_bins_are_modeled_and_never_count_as_measured() -> None:
    crossing = usage_slices.collect(
        "run-3", "acct", (DAY - 50.0, DAY + 50.0), charged=10, windows=(FIRST, SECOND)
    )
    inside = usage_slices.collect(
        "run-4", "acct", (10.0, 20.0), charged=7, windows=(FIRST, SECOND)
    )

    assert [item.basis for item in crossing] == ["modeled", "modeled"]
    assert usage_slices.measured_units(crossing) == 0
    assert usage_slices.measured_units(crossing + inside) == 7


def test_unavailable_provider_evidence_is_unmeasured_not_zero() -> None:
    (only,) = usage_slices.collect(
        "run-5", "acct", (10.0, 20.0), charged=None, windows=(FIRST,)
    )

    assert (only.units, only.basis) == (None, "unmeasured")
    assert usage_slices.measured_units((only,)) == 0


def test_windows_that_do_not_cover_the_run_leave_it_unmeasured() -> None:
    (only,) = usage_slices.collect(
        "run-6", "acct", (DAY - 10.0, DAY + 10.0), charged=5, windows=(FIRST,)
    )

    assert only == UNMEASURED


def test_overlapping_gap_and_empty_windows_leave_run_unmeasured() -> None:
    overlap = (FIRST, Window(start=DAY / 2, end=2 * DAY, allowance=1500))
    gap = (
        Window(start=0.0, end=50.0, allowance=1000),
        Window(start=60.0, end=120.0, allowance=1500),
    )
    empty = (
        Window(start=100.0, end=100.0, allowance=1000),
        Window(start=200.0, end=100.0, allowance=1000),
    )

    assert usage_slices.collect(
        "run-6", "acct", (10.0, DAY + 10.0), charged=5, windows=overlap
    ) == (UNMEASURED,)
    assert usage_slices.collect(
        "run-6", "acct", (10.0, 100.0), charged=5, windows=gap
    ) == (UNMEASURED,)
    assert usage_slices.collect(
        "run-6", "acct", (10.0, 100.0), charged=5, windows=empty
    ) == (UNMEASURED,)


def test_receipt_preserves_a_measured_zero_charge() -> None:
    receipt = {
        "run_id": "run-6",
        "account": "acct",
        "started_at": 10,
        "ended_at": 20,
        "charged_units": 0,
        "windows": [{"reset_start": 0, "reset_end": DAY, "allowance": 1000}],
    }

    (only,) = usage_slices.from_receipt("run-6", "acct", json.dumps(receipt))

    assert (only.units, only.allowance, only.basis) == (0, 1000, "measured")

    bad_fields = (
        {"started_at": True},
        {"ended_at": False},
        {"ended_at": 9},
        {"charged_units": -1},
        {"charged_units": False},
        {"windows": [None]},
    )
    for fields in bad_fields:
        assert usage_slices.from_receipt(
            "run-6", "acct", json.dumps(receipt | fields)
        ) == (UNMEASURED,)
    assert usage_slices.from_receipt("run-6", "acct", "{") == (UNMEASURED,)
