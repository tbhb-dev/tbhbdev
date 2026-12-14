"""The agent CLI refuses a run name before contacting the selected host."""

import socket
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import settings as agent_settings
from tbhbdev.testing.builders.agent import settings
from tbhbdev.testing.builders.agent_driver import launch_arguments, setup
from tbhbdev.testing.fixtures.agent_cli_example import run_agent

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.usefixtures("isolated_home")
@pytest.mark.parametrize("name", ["prepare-EXAMPLE-MACOS", "prepare-EXAMPLEHOST01"])
def test_launch_refuses_a_name_that_contains_a_host_name(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
) -> None:
    remote = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(socket, "gethostname", lambda: "examplehost01.example.test")
    monkeypatch.setattr(agent_settings, "load", settings)
    args = launch_arguments(remote.prompt)
    args[-2] = name

    assert run_agent(args) == 1
    assert remote.records("ssh", limits=True) == []
    assert (
        capsys.readouterr().err
        == "tbhbdev agent launch: run name contains a host name\n"
    )


@pytest.mark.usefixtures("isolated_home")
def test_launch_refuses_a_start_ref_that_contains_a_host_name(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    remote = setup(tmp_path, monkeypatch)
    host = "examplehost01.example.test"
    monkeypatch.setattr(socket, "gethostname", lambda: host)
    monkeypatch.setattr(agent_settings, "load", settings)
    ref = f"refs/heads/agent/topic-{host.split('.', maxsplit=1)[0].upper()}"
    args = launch_arguments(remote.prompt, "--fetch-ref", ref, "--start-ref", ref)

    assert run_agent(args) == 1
    assert remote.records("ssh", limits=True) == []
    assert (
        capsys.readouterr().err
        == "tbhbdev agent launch: start ref contains a host name\n"
    )
