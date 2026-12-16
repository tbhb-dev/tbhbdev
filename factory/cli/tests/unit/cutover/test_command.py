"""Exercise the cutover report, which runs the Go `report` command."""

from typing import TYPE_CHECKING

from tbhbdev.cutover import command
from tbhbdev.support import process

if TYPE_CHECKING:
    import pytest
    from pytest_mock import MockerFixture, MockType


def found(mocker: MockerFixture, path: str | None) -> None:
    mocker.patch.object(command.shutil, "which", autospec=True, return_value=path)


def running(mocker: MockerFixture, result: process.Result) -> MockType:
    return mocker.patch.object(
        command.process, "run", autospec=True, return_value=result
    )


def test_the_documented_extract_and_events_go_to_the_go_report(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    done = process.Result(process.Outcome.OK, 0, b'{"readOnly":true}\n', b"")
    found(mocker, "/bin/next")
    run = running(mocker, done)
    assert command.main(["extract.json", "events.jsonl"], "cutover-report") == 0
    run.assert_called_once_with(
        ["/bin/next", "report", "extract.json", "events.jsonl"],
        timeout=command.TIMEOUT,
    )
    assert capsys.readouterr() == ('{"readOnly":true}\n', "")


def test_a_failed_go_report_keeps_its_status_and_message(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    done = process.Result(process.Outcome.FAILED, 1, b"", b"decode input\n")
    found(mocker, "/bin/next")
    running(mocker, done)
    assert command.main(["e.json", "v.jsonl"], "cutover-report") == 1
    assert capsys.readouterr() == ("", "decode input\n")


def test_a_timed_out_go_report_is_refused(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    done = process.Result(process.Outcome.TIMED_OUT, None, b"", b"")
    found(mocker, "/bin/next")
    running(mocker, done)
    assert command.main(["e.json", "v.jsonl"], "cutover-report") == 2
    assert "did not finish" in capsys.readouterr().err


def test_a_missing_go_binary_is_refused(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    found(mocker, None)
    assert command.main(["e.json", "v.jsonl"], "cutover-report") == 2
    assert "tbhbdev-next is not on the path" in capsys.readouterr().err


def test_a_missing_program_at_run_time_is_refused(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    done = process.Result(process.Outcome.MISSING, None, b"", b"")
    found(mocker, "/gone")
    running(mocker, done)
    assert command.main(["e.json", "v.jsonl"], "cutover-report") == 2
    assert "did not finish" in capsys.readouterr().err
