"""Each tool kind logs its serving build once per launch run."""

import json
from importlib import metadata
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

import tbhbdev
from tbhbdev import version
from tbhbdev.alpha.agent.bundle import stamp

if TYPE_CHECKING:
    from pathlib import Path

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
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "run.log"
    markers = tmp_path / "stamps"
    monkeypatch.setenv(stamp.LOG_ENV, str(log))
    monkeypatch.setenv(stamp.DIR_ENV, str(markers))
    monkeypatch.setattr(metadata, "distribution", _installed)

    stamp.record(["alpha", "identity", "trailer", "COMMIT_EDITMSG"])
    first = _expected_line("identity trailer")
    assert log.read_text(encoding="utf-8") == f"{first}\n"
    assert log.stat().st_mode & 0o777 == 0o640
    assert (markers / "identity.trailer").stat().st_mode & 0o777 == 0o600

    stamp.record(["alpha", "identity", "trailer", "OTHER_MSG"])
    assert log.read_text(encoding="utf-8") == f"{first}\n"

    stamp.record(["alpha", "pre-push-guard", "origin", "https://example.invalid/repo"])
    second = _expected_line("pre-push-guard")
    assert log.read_text(encoding="utf-8").splitlines() == [first, second]


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["alpha", "identity", "trailer", "msg"], "identity trailer"),
        (["alpha", "identity", "check", "msg"], "identity check"),
        (["alpha", "pre-push-guard", "origin", "url"], "pre-push-guard"),
        (["alpha", "run-stop-hook", "claude"], "run-stop-hook"),
        (["alpha", "pr", "create", "draft.md"], "pr create"),
        (["alpha", "pr", "--help"], "pr"),
        (["secret", "read"], "secret"),
        (["alpha"], "alpha"),
    ],
)
def test_kind_is_derived_from_command_words(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    expected: str,
) -> None:
    log = tmp_path / "run.log"
    monkeypatch.setenv(stamp.LOG_ENV, str(log))
    monkeypatch.setenv(stamp.DIR_ENV, str(tmp_path / "stamps"))
    monkeypatch.setattr(metadata, "distribution", _installed)

    stamp.record(argv)

    assert log.read_text(encoding="utf-8") == f"{_expected_line(expected)}\n"


@pytest.mark.parametrize("argv", [[], ["--version"], ["--help"], ["alpha", "../bad"]])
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

    stamp.record(["alpha", "identity", "trailer"])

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
    build_module: object,
    expected: str,
) -> None:
    def missing(_name: str) -> FakeDistribution:
        raise metadata.PackageNotFoundError

    log = tmp_path / "run.log"
    monkeypatch.setenv(stamp.LOG_ENV, str(log))
    monkeypatch.setenv(stamp.DIR_ENV, str(tmp_path / "stamps"))
    monkeypatch.setattr(metadata, "distribution", missing)
    monkeypatch.setattr(version, "build_module", lambda: build_module)

    stamp.record(["alpha", "run-stop-hook", "codex"])

    assert (
        log.read_text(encoding="utf-8")
        == f"{_expected_line('run-stop-hook', expected)}\n"
    )


def test_unwritable_log_path_raises_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unwritable = tmp_path / "as-directory"
    unwritable.mkdir()
    monkeypatch.setenv(stamp.LOG_ENV, str(unwritable))
    monkeypatch.setenv(stamp.DIR_ENV, str(tmp_path / "stamps"))
    monkeypatch.setattr(metadata, "distribution", _installed)

    stamp.record(["alpha", "identity", "trailer"])


def test_unwritable_marker_directory_raises_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("file", encoding="utf-8")
    log = tmp_path / "run.log"
    monkeypatch.setenv(stamp.LOG_ENV, str(log))
    monkeypatch.setenv(stamp.DIR_ENV, str(blocked))

    stamp.record(["alpha", "identity", "trailer"])

    assert not log.exists()
