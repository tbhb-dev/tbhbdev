"""Check the wire shape and defaults of a local run record."""

import json

import pytest
from agent_example import LINUX, settings
from driver_run_example import BUILD

from tbhbdev.alpha.agent.decisions.limits import AdmissionReading
from tbhbdev.alpha.agent.driver.decisions.metadata import (
    Run,
    check_name,
    parse_record,
    record_fields,
)
from tbhbdev.alpha.agent.model import Invalid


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
    expected.launched_by = ("tools", "session-1")
    expected.ignore_limits = True
    expected.admission = AdmissionReading(1.25, 8, 12_582_912, pressure, 1, 3)
    fields = record_fields(expected)
    assert fields["cleaning"] is False
    if older_record:
        fields["cleaning"] = True
        for name in ("launcher", "launcher_session", "ignore_limits", "admission"):
            del fields[name]
    saved = parse_record(settings(), "sample", json.dumps(fields))
    assert saved.host == expected.host
    assert saved.request == expected.request
    assert saved.started == expected.started
    assert saved.owner == expected.owner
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
