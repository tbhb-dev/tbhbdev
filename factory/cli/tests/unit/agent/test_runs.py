"""Look up and stop a run by its run key."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import lifecycle, metadata, runs, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.driver.launch import prepare
from tbhbdev.agent.launch import command as launch_command
from tbhbdev.agent.model import Invalid
from tbhbdev.support import ssh
from tbhbdev.testing.builders.agent import settings
from tbhbdev.testing.builders.agent_driver import launch_arguments

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

HOST = "example-linux"


@pytest.fixture
def saved(mocker: MockerFixture, isolated_home: object) -> None:
    assert isolated_home
    config = settings()
    mocker.patch.object(agent_settings, "load", return_value=config)
    args = launch_command.build_parser("agent").parse_args(
        launch_arguments("brief.md")[1:]
    )
    metadata.save(prepare(config, args))


@pytest.mark.usefixtures("isolated_home")
def test_unknown_key_has_no_status(mocker: MockerFixture) -> None:
    mocker.patch.object(agent_settings, "load", return_value=settings())
    assert runs.lookup("sample") is None


@pytest.mark.usefixtures("saved")
def test_lookup_reads_the_host_phase(mocker: MockerFixture) -> None:
    reading = transport.Reading(
        phase="running", exit_code=None, launched=True, session=True, text=""
    )
    mocker.patch.object(transport, "read", return_value=reading)
    mocker.patch.object(lifecycle, "process_lost", return_value=False)
    assert runs.lookup("sample") == runs.Status("sample", HOST, "running", None)
    mocker.patch.object(lifecycle, "process_lost", return_value=True)
    assert runs.lookup("sample") == runs.Status("sample", HOST, "dead", None)


@pytest.mark.usefixtures("saved")
def test_lookup_names_an_unreachable_host_unknown(mocker: MockerFixture) -> None:
    mocker.patch.object(transport, "read", side_effect=ssh.TransportError("offline"))
    assert runs.lookup("sample") == runs.Status("sample", HOST, "unknown", None)


@pytest.mark.usefixtures("saved")
def test_stop_kills_the_recorded_run(mocker: MockerFixture) -> None:
    kill = mocker.patch.object(lifecycle, "kill", return_value=0)
    assert runs.stop("sample") == runs.Stopped("sample")
    kill.assert_called_once()
    kill.side_effect = Invalid("sample: could not reach host")
    assert runs.stop("sample") == runs.Failed("sample", "sample: could not reach host")
    kill.side_effect = transport.CollisionError("taken")
    assert runs.stop("sample") == runs.Failed("sample", "sample: not owner")
    assert not metadata.metadata_path("sample").exists()


@pytest.mark.usefixtures("isolated_home")
def test_stop_without_a_record_kills_the_local_run(mocker: MockerFixture) -> None:
    mocker.patch.object(agent_settings, "load", return_value=settings())
    kill = mocker.patch.object(lifecycle, "kill_local", side_effect=[0, 3])
    assert runs.stop("sample") == runs.Stopped("sample")
    assert runs.stop("sample") == runs.Failed("sample", "exit 3", 3)
    assert kill.call_count == 2
