"""The public CLI dispatches both bundle commands."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import Mock

from agent_cli_example import run_agent
lazy import pytest

if TYPE_CHECKING:
    from collections.abc import Callable


def test_launch_command_runs_inside_telemetry(monkeypatch: pytest.MonkeyPatch) -> None:
    launch = Mock(return_value=7)

    def run_with_telemetry(main: Callable[[], int]) -> int:
        launch.assert_not_called()
        return main()

    telemetry = Mock(side_effect=run_with_telemetry)
    monkeypatch.setattr("tbhbdev.alpha.agent.launch.command.main", launch)
    monkeypatch.setattr("tbhbdev.telemetry.command", telemetry)

    assert run_agent(["launch", "--host", "example"]) == 7
    telemetry.assert_called_once()
    launch.assert_called_once_with(["--host", "example"], "tbhbdev alpha agent launch")


def test_launch_command_requires_host(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_agent(["launch"]) == 1
    assert capsys.readouterr().err == "tbhbdev alpha agent launch: --host is required\n"


def test_run_command_needs_a_run_name(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_agent(["run"]) == 1
    assert capsys.readouterr().err == "tbhbdev alpha agent run: run name is required\n"
