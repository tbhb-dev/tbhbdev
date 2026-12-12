"""Look up and stop a run by its run key."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import lifecycle, metadata, runs, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.driver import dispatch, hosts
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
    mocker.patch.object(agent_settings, "load", autospec=True, return_value=config)
    args = launch_command.build_parser("agent").parse_args(
        launch_arguments("brief.md")[1:]
    )
    metadata.save(prepare(config, args))


@pytest.mark.usefixtures("isolated_home")
def test_unknown_key_has_no_status(mocker: MockerFixture) -> None:
    mocker.patch.object(agent_settings, "load", autospec=True, return_value=settings())
    assert runs.lookup("sample") is None


@pytest.mark.usefixtures("saved")
def test_lookup_reads_the_host_phase(mocker: MockerFixture) -> None:
    reading = transport.Reading(
        phase="running", exit_code=None, launched=True, session=True, text=""
    )
    mocker.patch.object(transport, "read", autospec=True, return_value=reading)
    lost = mocker.patch.object(lifecycle, "process_lost", autospec=True)
    lost.return_value = False
    assert runs.lookup("sample") == runs.Status("sample", HOST, "running", None)
    lost.return_value = True
    assert runs.lookup("sample") == runs.Status("sample", HOST, "dead", None)


@pytest.mark.usefixtures("saved")
def test_lookup_names_an_unreachable_host_unknown(mocker: MockerFixture) -> None:
    mocker.patch.object(
        transport, "read", autospec=True, side_effect=ssh.TransportError("offline")
    )
    assert runs.lookup("sample") == runs.Status("sample", HOST, "unknown", None)


@pytest.mark.usefixtures("saved")
def test_stop_kills_the_recorded_run(mocker: MockerFixture) -> None:
    kill = mocker.patch.object(lifecycle, "kill", autospec=True, return_value=0)
    assert runs.stop("sample") == runs.Stopped("sample")
    kill.assert_called_once()
    kill.side_effect = Invalid("sample: could not reach host")
    assert runs.stop("sample") == runs.Failed("sample", "sample: could not reach host")
    kill.side_effect = transport.CollisionError("taken")
    assert runs.stop("sample") == runs.Failed("sample", "sample: not owner")
    assert not metadata.metadata_path("sample").exists()


@pytest.mark.usefixtures("isolated_home")
def test_stop_without_a_record_kills_the_local_run(mocker: MockerFixture) -> None:
    mocker.patch.object(agent_settings, "load", autospec=True, return_value=settings())
    kill = mocker.patch.object(
        lifecycle, "kill_local", autospec=True, side_effect=[0, 3]
    )
    assert runs.stop("sample") == runs.Stopped("sample")
    assert runs.stop("sample") == runs.Failed("sample", "exit 3", 3)
    assert kill.call_count == 2


def _launch() -> runs.LaunchAnswer:
    args = launch_command.build_parser("agent").parse_args(
        launch_arguments("brief.md")[1:]
    )
    return launch_command.launch(args)


@pytest.mark.parametrize(
    ("outcome", "answer"),
    [
        (0, runs.Started("sample")),
        (hosts.NoHostError("none free"), runs.Wait("sample", "none free")),
        (200, runs.Refused("sample", "slot-full", 200)),
        (201, runs.Refused("sample", "reserve", 201)),
        (Invalid("bad commit"), runs.Refused("sample", "bad commit")),
        (75, runs.Failed("sample", "exit 75", 75)),
        (OSError("unreadable"), runs.Failed("sample", "unreadable")),
    ],
)
@pytest.mark.usefixtures("isolated_home")
def test_launch_answers_by_what_the_pipeline_did(
    mocker: MockerFixture, outcome: int | Exception, answer: runs.LaunchAnswer
) -> None:
    mocker.patch.object(
        launch_command, "_execute", autospec=True, side_effect=[outcome]
    )
    assert _launch() == answer


@pytest.mark.usefixtures("saved")
def test_launch_adopts_the_run_that_holds_the_key(mocker: MockerFixture) -> None:
    execute = mocker.patch.object(launch_command, "_execute", autospec=True)
    assert _launch() == runs.Adopted("sample")
    execute.assert_not_called()


@pytest.mark.usefixtures("isolated_home")
def test_launch_refuses_while_the_factory_is_stopped(mocker: MockerFixture) -> None:
    mocker.patch.object(dispatch, "refuse_while_stopped", autospec=True, return_value=1)
    assert _launch() == runs.Refused("sample", "factory-stopped", 1)
