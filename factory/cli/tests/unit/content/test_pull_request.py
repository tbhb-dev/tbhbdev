from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.content import pull_request
from tbhbdev.support.process import Outcome, Result


def stub(mocker: MockerFixture, result: Result) -> None:
    mocker.patch.object(pull_request, "run", autospec=True, return_value=result)


def test_refusals_carry_unquoted_field_paths(mocker: MockerFixture) -> None:
    stderr = b'_required_sections."Behavior change": conflicting values:\n    ./x:1\n'
    stub(mocker, Result(Outcome.FAILED, 1, b"", stderr))
    assert pull_request.vet({}, Path("cue")) == [
        (("_required_sections", "Behavior change"), "conflicting values")
    ]


@pytest.mark.parametrize(
    ("result", "why"),
    [
        (Result(Outcome.TIMED_OUT, None, b"", b""), "TIMED_OUT"),
        (
            Result(Outcome.FAILED, 1, b"", b"pull-request.cue:3:4: expected }\n"),
            "FAILED",
        ),
    ],
)
def test_a_tool_failure_stops_the_command(
    mocker: MockerFixture, result: Result, why: str
) -> None:
    stub(mocker, result)
    with pytest.raises(SystemExit, match=why):
        pull_request.vet({}, Path("cue"))


def test_an_unreadable_schema_stops_the_command(mocker: MockerFixture) -> None:
    mocker.patch.object(pull_request, "run", autospec=True, side_effect=OSError("no"))
    with pytest.raises(SystemExit, match="could not run: no"):
        pull_request.vet({}, Path("cue"))
