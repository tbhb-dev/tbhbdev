"""Exercise the build arm split and the build record."""

import json
from collections import Counter

import pytest

from tbhbdev.build_launch import arm


def test_the_same_issue_key_gets_the_same_arm() -> None:
    assert arm.assign("tbhb-dev/tbhbdev#3850") == arm.assign("tbhb-dev/tbhbdev#3850")


def test_equal_weights_split_keys_evenly() -> None:
    counts = Counter(arm.assign(f"tbhb-dev/tbhbdev#{n}") for n in range(3000))
    assert set(counts) == set(arm.ARMS)
    assert all(900 < count < 1100 for count in counts.values())


def test_a_weight_of_zero_never_gets_the_arm() -> None:
    weights = {"sonnet": 1.0, "hydrogen": 0.0, "codex": 1.0}
    got = {arm.assign(f"k{n}", weights) for n in range(500)}
    assert got == {"sonnet", "codex"}


def test_the_record_keeps_the_assigned_arm_and_the_arm_that_ran() -> None:
    key = "tbhb-dev/tbhbdev#3850"
    assigned = arm.assign(key)
    ran = next(a for a in arm.ARMS if a != assigned)
    record = arm.Build(key, "run-1", "agent/x", "tbhb-dev/tbhbdev", assigned, ran)
    data = json.loads(record.to_json())
    assert data["version"] == arm.VERSION
    assert data["assigned_arm"] == assigned
    assert data["ran_arm"] == ran


def test_started_build_records_the_assignment_as_the_arm_that_ran() -> None:
    record = arm.started("k#1", "run-1", "agent/x", "o/r")
    assert record.assigned_arm == arm.assign("k#1") == record.ran_arm


def test_a_build_with_an_unknown_arm_is_refused() -> None:
    with pytest.raises(ValueError, match="arm"):
        arm.Build("k#1", "run-1", "agent/x", "o/r", "sonnet", "gpt")
