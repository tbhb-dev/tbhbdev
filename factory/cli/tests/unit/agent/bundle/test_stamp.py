"""Each tool kind logs its serving build once per launch run."""

import json
from importlib import metadata
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

import tbhbdev
from tbhbdev import version
from tbhbdev.agent.bundle import stamp

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

COMMIT = "a" * 40
STAMP_COMMIT = "b" * 40


class FakeDistribution:
    def read_text(self, _name: str) -> str:
        return json.dumps({"vcs_info": {"commit_id": COMMIT}})


def _installed(_name: str) -> FakeDistribution:
    return FakeDistribution()


def _expected_line(kind: str, commit: str = COMMIT) -> str:
    return f"hook-build: kind={kind} commit={commit} module={tbhbdev.__file__}"


@pytest.fixture(autouse=True)
def clean_stamp_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(stamp.LOG_ENV, raising=False)
    monkeypatch.delenv(stamp.DIR_ENV, raising=False)


def test_first_call_writes_once_and_distinct_kinds_write_separately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    log = tmp_path / "run.log"
    markers = tmp_path / "stamps"
    monkeypatch.setenv(stamp.LOG_ENV, str(log))
    monkeypatch.setenv(stamp.DIR_ENV, str(markers))
    mocker.patch.object(metadata, "distribution", autospec=True, side_effect=_installed)

    stamp.record(["identity", "trailer", "COMMIT_EDITMSG"])
    first = _expected_line("identity trailer")
    assert log.read_text(encoding="utf-8") == f"{first}\n"
    assert log.stat().st_mode & 0o777 == 0o640
    assert (markers / "identity.trailer").stat().st_mode & 0o777 == 0o600

    stamp.record(["identity", "trailer", "OTHER_MSG"])
    assert log.read_text(encoding="utf-8") == f"{first}\n"

    stamp.record(["pre-push-guard", "origin", "https://example.invalid/repo"])
    second = _expected_line("pre-push-guard")
    assert log.read_text(encoding="utf-8").splitlines() == [first, second]


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["identity", "trailer", "msg"], "identity trailer"),
        (["identity", "check", "msg"], "identity check"),
        (["pre-push-guard", "origin", "url"], "pre-push-guard"),
        (["run-stop-hook", "claude"], "run-stop-hook"),
        (["pr", "create", "draft.md"], "pr create"),
        (["pr", "--help"], "pr"),
        (["secret", "read"], "secret"),
    ],
)
def test_kind_is_derived_from_command_words(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    argv: list[str],
    expected: str,
) -> None:
    log = tmp_path / "run.log"
    monkeypatch.setenv(stamp.LOG_ENV, str(log))
    monkeypatch.setenv(stamp.DIR_ENV, str(tmp_path / "stamps"))
    mocker.patch.object(metadata, "distribution", autospec=True, side_effect=_installed)

    stamp.record(argv)

    assert log.read_text(encoding="utf-8") == f"{_expected_line(expected)}\n"


@pytest.mark.parametrize("argv", [[], ["--version"], ["--help"], ["../bad"]])
def test_missing_or_unsafe_command_word_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    log = tmp_path / "run.log"
    monkeypatch.setenv(stamp.LOG_ENV, str(log))
    monkeypatch.setenv(stamp.DIR_ENV, str(tmp_path / "stamps"))

    stamp.record(argv)

    assert not log.exists()


@pytest.mark.parametrize(
    ("log_value", "dir_value"),
    [
        (None, None),
        ("log", None),
        (None, "stamps"),
        ("", "stamps"),
        ("log", ""),
    ],
)
def test_unset_or_empty_variables_write_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    log_value: str | None,
    dir_value: str | None,
) -> None:
    log = tmp_path / "run.log"
    markers = tmp_path / "stamps"
    if log_value is not None:
        monkeypatch.setenv(stamp.LOG_ENV, str(log) if log_value else "")
    if dir_value is not None:
        monkeypatch.setenv(stamp.DIR_ENV, str(markers) if dir_value else "")

    stamp.record(["identity", "trailer"])

    assert not log.exists()
    assert not markers.exists()


@pytest.mark.parametrize(
    ("build_module", "expected"),
    [
        (SimpleNamespace(COMMIT=STAMP_COMMIT), STAMP_COMMIT),
        (None, version.UNKNOWN),
    ],
)
def test_uses_build_stamp_when_package_is_not_installed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    build_module: object,
    expected: str,
) -> None:
    def missing(_name: str) -> FakeDistribution:
        raise metadata.PackageNotFoundError

    log = tmp_path / "run.log"
    monkeypatch.setenv(stamp.LOG_ENV, str(log))
    monkeypatch.setenv(stamp.DIR_ENV, str(tmp_path / "stamps"))
    mocker.patch.object(metadata, "distribution", autospec=True, side_effect=missing)
    mocker.patch.object(
        version, "build_module", autospec=True, side_effect=lambda: build_module
    )

    stamp.record(["run-stop-hook", "codex"])

    assert (
        log.read_text(encoding="utf-8")
        == f"{_expected_line('run-stop-hook', expected)}\n"
    )


def test_unwritable_log_path_raises_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    unwritable = tmp_path / "as-directory"
    unwritable.mkdir()
    monkeypatch.setenv(stamp.LOG_ENV, str(unwritable))
    monkeypatch.setenv(stamp.DIR_ENV, str(tmp_path / "stamps"))
    mocker.patch.object(metadata, "distribution", autospec=True, side_effect=_installed)

    stamp.record(["identity", "trailer"])


def test_unwritable_marker_directory_raises_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("file", encoding="utf-8")
    log = tmp_path / "run.log"
    monkeypatch.setenv(stamp.LOG_ENV, str(log))
    monkeypatch.setenv(stamp.DIR_ENV, str(blocked))

    stamp.record(["identity", "trailer"])

    assert not log.exists()
