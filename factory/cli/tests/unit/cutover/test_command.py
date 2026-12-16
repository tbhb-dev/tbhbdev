"""Exercise the cutover report, which runs the Go `report` command."""

from typing import TYPE_CHECKING

from tbhbdev.cutover import command
from tbhbdev.support import process

if TYPE_CHECKING:
    import pytest


def found(monkeypatch: pytest.MonkeyPatch, path: str | None) -> None:
    def which(_name: str) -> str | None:
        return path

    monkeypatch.setattr(command.shutil, "which", which)


def fake_run(calls: list[list[str]], result: process.Result) -> object:
    def run(argv: list[str], *, timeout: float) -> process.Result:
        assert timeout > 0
        calls.append(argv)
        return result

    return run


def test_the_documented_extract_and_events_go_to_the_go_report(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[list[str]] = []
    done = process.Result(process.Outcome.OK, 0, b'{"readOnly":true}\n', b"")
    found(monkeypatch, "/bin/next")
    monkeypatch.setattr(command.process, "run", fake_run(calls, done))
    assert command.main(["extract.json", "events.jsonl"], "cutover-report") == 0
    assert calls == [["/bin/next", "report", "extract.json", "events.jsonl"]]
    assert capsys.readouterr() == ('{"readOnly":true}\n', "")


def test_a_failed_go_report_keeps_its_status_and_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    done = process.Result(process.Outcome.FAILED, 1, b"", b"decode input\n")
    found(monkeypatch, "/bin/next")
    monkeypatch.setattr(command.process, "run", fake_run([], done))
    assert command.main(["e.json", "v.jsonl"], "cutover-report") == 1
    assert capsys.readouterr() == ("", "decode input\n")


def test_a_timed_out_go_report_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    done = process.Result(process.Outcome.TIMED_OUT, None, b"", b"")
    found(monkeypatch, "/bin/next")
    monkeypatch.setattr(command.process, "run", fake_run([], done))
    assert command.main(["e.json", "v.jsonl"], "cutover-report") == 2
    assert "did not finish" in capsys.readouterr().err


def test_a_missing_go_binary_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    found(monkeypatch, None)
    assert command.main(["e.json", "v.jsonl"], "cutover-report") == 2
    assert "tbhbdev-next is not on the path" in capsys.readouterr().err


def test_a_missing_program_at_run_time_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    done = process.Result(process.Outcome.MISSING, None, b"", b"")
    found(monkeypatch, "/gone")
    monkeypatch.setattr(command.process, "run", fake_run([], done))
    assert command.main(["e.json", "v.jsonl"], "cutover-report") == 2
    assert "did not finish" in capsys.readouterr().err
