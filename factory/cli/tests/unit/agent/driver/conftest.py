"""Provide a fake run host for the coordinator I/O tests."""

import dataclasses
from typing import TYPE_CHECKING

import pytest
from agent_driver_example import setup
from driver_scenarios import CONFIG, PREPARE, ticking

from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.driver import launch as coordinator
from tbhbdev.agent.driver import version_heal

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

    from agent_driver_example import Remote
    from pytest_mock import MockerFixture, MockType

    from tbhbdev.agent import model
    from tbhbdev.agent.driver.decisions.metadata import Run


@pytest.fixture(autouse=True)
def reset_version_heal() -> None:
    version_heal.reset()


@pytest.fixture
def prepare(mocker: MockerFixture) -> MockType:
    # Keep coverage of management for recorded runs from before the new default.
    def legacy_prepare(
        config: model.Settings,
        args: argparse.Namespace,
        *,
        host: model.Host | None = None,
    ) -> Run:
        run = PREPARE(config, args, host=host)
        run.request = dataclasses.replace(
            run.request,
            unsandboxed=args.unsandboxed is not None,
        )
        return run

    return mocker.patch.object(
        coordinator, "prepare", autospec=True, side_effect=legacy_prepare
    )


@pytest.fixture
def remote(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    isolated_home: Path,
    prepare: MockType,
) -> Remote:
    assert isolated_home.is_dir()
    assert prepare.call_count == 0
    result = setup(tmp_path, monkeypatch)
    mocker.patch.object(agent_settings, "load", autospec=True, return_value=CONFIG)

    ticking(monkeypatch, 10)
    return result
