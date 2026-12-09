"""Each wrapped Bazel invocation writes its own event file and sends one line."""

import json
import stat
from typing import TYPE_CHECKING

import pytest

from tbhbdev.bazel import wrapper

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from pytest_mock import MockerFixture

FAKE = """#!/bin/sh
for arg in "$@"; do
  case "$arg" in
    --build_event_json_file=*) file="${arg#*=}" ;;
  esac
done
printf '%s\\n' "$*" >> "$LOG"
[ -n "$file" ] && [ -z "${NO_EVENTS:-}" ] && printf '%s\\n' \
  '{"started":{"command":"build"}}' \
  '{"id":{"pattern":{"pattern":["//a:b"]}},"expanded":{}}' \
  "$STARTUP_EVENT" \
  '{"buildMetrics":{"timingMetrics":{"analysisPhaseTimeInMs":"40"}}}' \
  '{"finished":{"exitCode":{"name":"SUCCESS"}}}' > "$file"
exit "${EXIT:-0}"
"""


@pytest.fixture
def real(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    binary = tmp_path / "real-bazel"
    binary.write_text(FAKE)
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "calls.log"
    monkeypatch.setenv("TBHBDEV_BAZEL_REAL", str(binary))
    monkeypatch.setenv("LOG", str(log))
    options = [
        {"optionName": "startup_time", "optionValue": "125"},
        {"optionName": "restart_reason", "optionValue": "no_daemon"},
    ]
    command_line = {
        "commandLineLabel": "original",
        "sections": [
            {
                "sectionLabel": "command options",
                "optionList": {"option": options},
            },
        ],
    }
    monkeypatch.setenv(
        "STARTUP_EVENT", json.dumps({"structuredCommandLine": command_line})
    )
    return log


@pytest.fixture
def sent(mocker: MockerFixture) -> list[str]:
    bodies: list[str] = []

    def send(_endpoint: str | None, _keys: Mapping[str, str], body: str) -> None:
        bodies.append(body)

    mocker.patch.object(wrapper.records, "send", autospec=True, side_effect=send)
    return bodies


def event_files(log: Path) -> list[str]:
    return [
        word.removeprefix("--build_event_json_file=")
        for call in log.read_text().splitlines()
        for word in call.split()
        if word.startswith("--build_event_json_file=")
    ]


def test_each_invocation_gets_its_own_event_file(real: Path, sent: list[str]) -> None:
    assert wrapper.main(["build", "//a:b"], "tbhbdev bazel-wrapper") == 0
    assert wrapper.main(["test", "//a:b"], "tbhbdev bazel-wrapper") == 0

    files = event_files(real)
    assert len(files) == 2
    assert files[0] != files[1]
    assert len(sent) == 2


def test_the_line_summarizes_the_invocation(real: Path, sent: list[str]) -> None:
    wrapper.main(["--output_base=/x", "build", "//a:b"], "tbhbdev bazel-wrapper")

    record = json.loads(sent[0])
    assert record["event"] == "bazel_invocation"
    assert record["command"] == "build"
    assert record["class"] == "narrow"
    assert record["finished"] is True
    assert real.read_text().startswith(
        "--output_base=/x build --build_event_json_file="
    )


@pytest.mark.usefixtures("real")
def test_the_real_exit_code_is_kept(
    sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EXIT", "3")

    assert wrapper.main(["build", "//a:b"], "tbhbdev bazel-wrapper") == 3
    assert len(sent) == 1


@pytest.mark.usefixtures("real")
def test_failure_before_bazel_writes_events_keeps_the_exit_code(
    sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NO_EVENTS", "1")
    monkeypatch.setenv("EXIT", "2")

    assert wrapper.main(["build", "//a:b"], "tbhbdev bazel-wrapper") == 2
    assert sent == []


@pytest.mark.parametrize("command", ["info", "clean", "version", "shutdown"])
def test_other_commands_pass_through(real: Path, sent: list[str], command: str) -> None:
    assert wrapper.main([command], "tbhbdev bazel-wrapper") == 0

    assert real.read_text() == f"{command}\n"
    assert sent == []


def test_run_arguments_after_the_separator_are_untouched(
    real: Path, sent: list[str]
) -> None:
    wrapper.main(["run", "//a:b", "--", "--flag"], "tbhbdev bazel-wrapper")

    call = real.read_text().split()
    assert call[0] == "run"
    assert call[-2:] == ["--", "--flag"]
    assert len(sent) == 1


def test_a_missing_real_binary_is_a_usage_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("TBHBDEV_BAZEL_REAL", raising=False)

    assert wrapper.main(["build"], "tbhbdev bazel-wrapper") == 2
    assert "TBHBDEV_BAZEL_REAL" in capsys.readouterr().err


@pytest.mark.usefixtures("real")
def test_counts_are_appended_to_the_run_file(
    sent: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    counts = tmp_path / "run.bazel-counts"
    monkeypatch.setenv("TBHBDEV_BAZEL_COUNTS", str(counts))

    wrapper.main(["build", "//a:b"], "tbhbdev bazel-wrapper")
    wrapper.main(["info"], "tbhbdev bazel-wrapper")

    lines = counts.read_text().splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert isinstance(first["started_ns"], int)
    assert first["wall_seconds"] > 0
    assert first["server_start_seconds"] == 0.125
    assert first["analysis_seconds"] == 0.04
    assert {key: first[key] for key in wrapper.build_events.COUNT_KEYS} == {
        "remote_hits": None,
        "disk_hits": None,
        "executed": None,
        "cacheable": None,
    }
    assert json.loads(lines[1])["server_start_seconds"] is None
    assert len(sent) == 1
