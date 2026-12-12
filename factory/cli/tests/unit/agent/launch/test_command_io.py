"""Exercise in-process launch outcomes and reuse of a recorded run key."""

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent.launch import command
from tbhbdev.testing.builders.agent import LINUX, settings

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture


@pytest.fixture
def options(isolated_home: Path, mocker: MockerFixture) -> command.LaunchOptions:
    prompt = isolated_home / "brief.md"
    prompt.write_text("Write an answer.\n")
    mocker.patch.object(command.settings, "load", autospec=True, side_effect=settings)
    mocker.patch.object(
        command.cli_bundle,
        "installed",
        autospec=True,
        return_value=(b"cli", "a" * 40, "b" * 64),
    )
    mocker.patch.object(
        command.transport,
        "shell",
        autospec=True,
        return_value="0.5 4 33554432 16777216 100 0 - -",
    )
    mocker.patch.object(command.transport, "call", autospec=True)
    return command.LaunchOptions(
        name="sample",
        prompt_file=str(prompt),
        model="example-model",
        effort="high",
        profile="scratch",
        host=LINUX.name,
    )


@pytest.mark.parametrize(
    ("code", "outcome"), [(0, "started"), (200, "wait"), (203, "failed")]
)
def test_launch_reports_startup_outcome(
    options: command.LaunchOptions, mocker: MockerFixture, code: int, outcome: str
) -> None:
    mocker.patch.object(command.ship, "send", autospec=True)
    mocker.patch.object(
        command.startup, "poll_launch", autospec=True, return_value=code
    )

    result = command.launch(options)

    assert result.outcome == outcome
    assert result.exit_code == code


def test_launch_adopts_the_run_key_without_shipping_again(
    options: command.LaunchOptions, mocker: MockerFixture
) -> None:
    sent = mocker.patch.object(command.ship, "send", autospec=True)
    mocker.patch.object(command.startup, "poll_launch", autospec=True, return_value=0)
    started = command.launch(options)

    adopted = command.launch(replace(options, prompt_file="missing.md"))
    record = command.metadata.lookup(settings(), options.name)

    assert adopted.outcome == "adopted"
    assert started.run is not None
    assert adopted.run is not None
    assert record is not None
    assert adopted.run.run_id == started.run.run_id == record.run_id
    assert command.metadata.lookup(settings(), "unknown") is None
    sent.assert_called_once()


def test_launch_refuses_an_invalid_request(options: command.LaunchOptions) -> None:
    result = command.launch(replace(options, profile="build"))

    assert result.outcome == "refused"
    assert str(result.error) == "--repo is required"
    assert result.run is None
