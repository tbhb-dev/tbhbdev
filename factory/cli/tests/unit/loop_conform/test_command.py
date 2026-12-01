lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest

from tbhbdev.loop_conform import command

CATALOG: command.criteria.Catalog = {
    "criteria": [
        {"id": "A", "level": "SHOULD", "checks": ["K1"]},
        {"id": "B", "level": "MUST", "checks": ["K2"]},
        {"id": "C", "level": "MUST", "checks": ["K3", "K4"]},
    ],
    "checks": [
        {"id": "K1", "criteria": ["A"], "input": "pull request body"},
        {"id": "K2", "criteria": ["B"], "input": "commit message"},
        {"id": "K3", "criteria": ["C"], "input": "diff"},
        {"id": "K4", "criteria": ["B", "C"], "input": "diff"},
    ],
}


def passes(_loop: Path) -> command.Result:
    return command.Result("PASS", "fine")


def fails(_loop: Path) -> command.Result:
    return command.Result("FAIL", "broken")


def unreadable(_loop: Path) -> command.Result:
    message = "no such file"
    raise OSError(message)


@pytest.fixture
def loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(command.criteria, "load", lambda: CATALOG)
    return tmp_path


def stub(
    monkeypatch: pytest.MonkeyPatch, **checks: Callable[[Path], command.Result]
) -> None:
    monkeypatch.setattr(command, "CHECKS", checks)


def test_all_must_checks_pass_exits_zero(
    loop: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stub(monkeypatch, K2=passes, K3=passes, K4=passes)
    assert command.main(["loop", "conform", str(loop)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "K2 B PASS fine",
        "K3 C PASS fine",
        "K4 B,C PASS fine",
        "SUMMARY pass=3 fail=0 skip=0",
    ]


def test_failure_exits_one_and_prints_the_reason(
    loop: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stub(monkeypatch, K2=passes, K3=fails, K4=passes)
    assert command.main(["loop", "conform", str(loop)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert "K3 C FAIL broken" in lines
    assert lines[-1] == "SUMMARY pass=2 fail=1 skip=0"


def test_unbuilt_must_check_skips_and_exits_one(
    loop: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stub(monkeypatch, K2=passes, K3=passes)
    assert command.main(["loop", "conform", str(loop)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert "K4 B,C SKIP check not built" in lines
    assert lines[-1] == "SUMMARY pass=2 fail=0 skip=1"


def test_allow_skip_names_the_skipped_check(
    loop: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stub(monkeypatch, K2=passes, K3=passes)
    argv = ["loop", "conform", str(loop), "--allow-skip", "K4"]
    assert command.main(argv) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "SUMMARY pass=2 fail=0 skip=1"


def test_allow_skip_of_another_check_does_not_excuse_the_skip(
    loop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub(monkeypatch, K2=passes, K3=passes)
    argv = ["loop", "conform", str(loop), "--allow-skip", "K2"]
    assert command.main(argv) == 1


def test_allow_skip_does_not_excuse_a_failure(
    loop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub(monkeypatch, K2=passes, K3=fails, K4=passes)
    argv = ["loop", "conform", str(loop), "--allow-skip", "K3"]
    assert command.main(argv) == 1


def test_should_check_is_not_run(loop: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub(monkeypatch, K1=fails, K2=passes, K3=passes, K4=passes)
    assert command.main(["loop", "conform", str(loop)]) == 0


def test_missing_loop_exits_two(loop: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert command.main(["loop", "conform", str(loop / "absent")]) == 2
    assert "cannot read" in capsys.readouterr().err


def test_unreadable_check_input_exits_two(
    loop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub(monkeypatch, K2=unreadable)
    assert command.main(["loop", "conform", str(loop)]) == 2


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["loop"],
        ["loop", "conform"],
        ["conform", "loop", "x"],
        ["loop", "conform", "x", "y"],
        ["loop", "conform", "x", "--unknown"],
        ["loop", "conform", "x", "--allow-skip"],
    ],
)
def test_usage_error_exits_64(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert command.main(argv) == 64
    assert "usage:" in capsys.readouterr().err


def test_allow_skip_naming_no_must_check_exits_64(loop: Path) -> None:
    argv = ["loop", "conform", str(loop), "--allow-skip", "K1"]
    assert command.main(argv) == 64
