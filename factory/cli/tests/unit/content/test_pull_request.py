import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev import cue_runtime
from tbhbdev.content import pull_request
from tbhbdev.support.process import Outcome, Result


def stub(mocker: MockerFixture, result: Result) -> None:
    mocker.patch.object(cue_runtime, "resolve", return_value="cue")
    mocker.patch.object(pull_request, "run", return_value=result)


def test_refusals_carry_unquoted_field_paths(mocker: MockerFixture) -> None:
    stderr = b'_required_sections."Behavior change": conflicting values:\n    ./x:1\n'
    stub(mocker, Result(Outcome.FAILED, 1, b"", stderr))
    assert pull_request.vet({}) == [
        (("_required_sections", "Behavior change"), "conflicting values")
    ]


def test_an_accepted_record_has_no_refusals(mocker: MockerFixture) -> None:
    stub(mocker, Result(Outcome.OK, 0, b"", b""))
    assert pull_request.vet({}) == []


@pytest.mark.parametrize(
    ("result", "why"),
    [
        (Result(Outcome.TIMED_OUT, None, b"", b""), "TIMED_OUT"),
        (Result(Outcome.MISSING, None, b"", b""), "MISSING"),
        (
            Result(Outcome.FAILED, 1, b"", b"pull-request.cue:3:4: expected }\n"),
            "refused the schema",
        ),
    ],
)
def test_a_tool_failure_stops_the_command(
    mocker: MockerFixture, result: Result, why: str
) -> None:
    stub(mocker, result)
    with pytest.raises(SystemExit, match=why):
        pull_request.vet({})
