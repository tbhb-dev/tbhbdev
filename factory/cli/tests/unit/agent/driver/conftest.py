"""Provide a fake run host for the coordinator I/O tests."""

import dataclasses
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.driver import launch as coordinator
from tbhbdev.agent.driver import version_heal
from tbhbdev.testing.builders.agent_driver import setup
from tbhbdev.testing.builders.driver_scenarios import CONFIG, PREPARE, ticking

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

    from pytest_mock import MockerFixture

    from tbhbdev.agent import model
    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.testing.builders.agent_driver import Remote


@pytest.fixture(autouse=True)
def reset_version_heal() -> None:
    version_heal.reset()


@pytest.fixture
def remote(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    isolated_home: Path,
) -> Remote:
    assert isolated_home.is_dir()
    result = setup(tmp_path, monkeypatch)

    def load() -> model.Settings:
        return CONFIG

    mocker.patch.object(agent_settings, "load", autospec=False, new=load)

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

    mocker.patch.object(coordinator, "prepare", autospec=False, new=legacy_prepare)

    ticking(monkeypatch, 10)
    return result
