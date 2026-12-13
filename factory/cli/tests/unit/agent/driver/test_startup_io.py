"""Exercise coordinator startup through fake tools and run records."""

from typing import TYPE_CHECKING

import pytest
from agent_cli_example import launch

from tbhbdev.agent import metadata, transport
from tbhbdev.agent.driver import launch as coordinator
from tbhbdev.agent.driver import startup
from tbhbdev.support import ssh
from tbhbdev.testing.builders.driver_scenarios import CONFIG, PREPARE
lazy from tbhbdev.agent import model

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tbhbdev.testing.builders.agent_driver import Remote


@pytest.mark.parametrize("reason", ["policy refused", "host tainted"])
@pytest.mark.parametrize("full_access", [False, True])
def test_refused_launch_leaves_no_metadata(
    remote: Remote,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
    reason: str,
    full_access: bool,
) -> None:
    if full_access:
        mocker.patch.object(coordinator, "prepare", autospec=True, side_effect=PREPARE)
    remote.configure(launch={"exit_code": "1\n", "log": reason + "\n"})
    assert launch(remote) == 1
    assert capsys.readouterr() == (f"sample: exit_code=1\n{reason}\n", "")
    assert not metadata.metadata_path("sample").exists()
    assert not (remote.state / "sample.owner").exists()
    trash = next((remote.state / "trash").iterdir())
    assert (trash / "sample.log").read_text() == reason + "\n"

    remote.configure(launch={"launched": ""})
    assert launch(remote) == 0
    assert metadata.metadata_path("sample").exists()


@pytest.mark.parametrize(("rc", "launched"), [(0, False), (0, True), (7, True)])
def test_completed_launch_keeps_metadata(
    remote: Remote, rc: int, launched: bool
) -> None:
    records = {"exit_code": f"{rc}\n"}
    if launched:
        records["launched"] = ""
    remote.configure(launch=records)
    assert launch(remote) == rc
    assert metadata.metadata_path("sample").exists()
    assert (remote.state / "sample.owner").exists()


@pytest.mark.parametrize("rc", [0, 7])
def test_rc_first(remote: Remote, capsys: pytest.CaptureFixture[str], rc: int) -> None:
    remote.configure(
        launch={"exit_code": f"{rc}\n", "log": "setup stopped\n", "launched": ""}
    )
    assert launch(remote) == rc
    assert capsys.readouterr() == (f"sample: exit_code={rc}\nsetup stopped\n", "")
    assert remote.records("tmux")[-1]["args"] == [
        "-S",
        str(remote.root / "sockets/agents"),
        "-f",
        "/dev/null",
        "kill-session",
        "-t",
        "=ag-sample",
    ]


def test_launch_polls_then_acknowledges(remote: Remote) -> None:
    remote.configure(ssh=[None, None, {"out": "preparing\n\n0\n1\n"}, None])
    assert launch(remote) == 0
    assert len(remote.records("ssh")) == 4


def test_launch_poll_interval_and_budget(remote: Remote, mocker: MockerFixture) -> None:
    assert launch(remote) == 0
    run = metadata.load(CONFIG, "sample")
    ticks = iter([0, 1, 1, 2])
    sleeps: list[float] = []
    clock = {"monotonic": lambda: next(ticks), "sleep": sleeps.append}
    outcomes = iter([False, True])
    timeouts: list[float] = []

    def read(
        settings: model.Settings,
        host: model.Host,
        name: tuple[str, str],
        *,
        timeout: float,
    ) -> transport.Reading:
        assert settings == CONFIG
        assert host == run.host
        assert name == ("sample", metadata.load(CONFIG, "sample").owner)
        timeouts.append(timeout)
        return transport.Reading(
            "unknown", None, launched=next(outcomes), session=True, text=""
        )

    mocker.patch.object(transport, "read", autospec=True, side_effect=read)
    assert startup.poll_launch(CONFIG, run, 120, **clock) == 0
    assert timeouts == [120, 119]
    assert sleeps == [0.5]


def test_launch_deadline_returns_unconfirmed(
    remote: Remote, mocker: MockerFixture
) -> None:
    assert launch(remote) == 0
    run = metadata.load(CONFIG, "sample")
    ticks = iter([0.0, 120.0])
    sleeps: list[float] = []
    clock = {"monotonic": lambda: next(ticks), "sleep": sleeps.append}
    reading = transport.Reading("unknown", None, launched=False, session=True, text="")
    read = mocker.patch.object(transport, "read", autospec=True, return_value=reading)
    unconfirmed = mocker.patch.object(
        startup, "unconfirmed", autospec=True, return_value=7
    )

    assert startup.poll_launch(CONFIG, run, 120, **clock) == 7
    read.assert_called_once_with(CONFIG, run.host, (run.name, run.owner), timeout=120)
    unconfirmed.assert_called_once_with(CONFIG, run, "unknown")
    assert sleeps == []


def test_launch_returns_while_host_setup_runs(
    remote: Remote, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch(remote) == 0
    run = metadata.load(CONFIG, "sample")
    sleeps: list[float] = []
    clock = {"monotonic": lambda: 0.0, "sleep": sleeps.append}
    slow = transport.Reading("shims", None, launched=False, session=True, text="")
    read = mocker.patch.object(transport, "read", autospec=True, return_value=slow)
    unconfirmed = mocker.patch.object(startup, "unconfirmed", autospec=True)
    assert startup.poll_launch(CONFIG, run, 120, **clock) == 0
    assert read.call_count == 1
    assert sleeps == []
    unconfirmed.assert_not_called()
    assert "launched" in capsys.readouterr().out


def test_launch_poll_reports_unconfirmed_at_deadline(
    remote: Remote, mocker: MockerFixture
) -> None:
    assert launch(remote) == 0
    run = metadata.load(CONFIG, "sample")
    slow = transport.Reading("unknown", None, launched=False, session=True, text="")
    mocker.patch.object(transport, "read", autospec=True, return_value=slow)
    unconfirmed = mocker.patch.object(
        startup, "unconfirmed", autospec=True, return_value=75
    )
    sleeps: list[float] = []
    clock = {"monotonic": lambda: 121.0, "sleep": sleeps.append}
    assert startup.poll_launch(CONFIG, run, 120, **clock) == 75
    unconfirmed.assert_called_once_with(CONFIG, run, "unknown")


def test_launch_deadline_reports_unconfirmed(
    remote: Remote, mocker: MockerFixture
) -> None:
    assert launch(remote) == 0
    run = metadata.load(CONFIG, "sample")
    deadline = 120.0
    ticks = iter([deadline - 1, deadline])
    sleeps: list[float] = []
    reading = transport.Reading("unknown", None, launched=False, session=True, text="")
    read = mocker.patch.object(transport, "read", autospec=True, return_value=reading)
    unconfirmed = mocker.patch.object(
        startup, "unconfirmed", autospec=True, return_value=1
    )

    assert (
        startup.poll_launch(
            CONFIG, run, deadline, monotonic=lambda: next(ticks), sleep=sleeps.append
        )
        == unconfirmed.return_value
    )
    read.assert_called_once_with(CONFIG, run.host, (run.name, run.owner), timeout=1.0)
    unconfirmed.assert_called_once_with(CONFIG, run, "unknown")
    assert sleeps == []


def test_owner_lost_during_launch_poll(
    remote: Remote,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def read(*_args: object, **_kwargs: object) -> transport.Reading:
        message = "owner lost"
        raise transport.CollisionError(message)

    mocker.patch.object(transport, "read", autospec=True, side_effect=read)
    assert launch(remote) == 1
    assert "not owner" in capsys.readouterr().err
    assert not metadata.metadata_path("sample").exists()


def test_unconfirmed_launch_stops_its_own_session(
    remote: Remote,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    remote.configure(kill_rc="124\n")
    mocker.patch.object(
        transport,
        "read",
        autospec=True,
        side_effect=[
            ssh.TransportError("lost poll"),
            transport.Reading("finished", 124, launched=False, session=False, text=""),
        ],
    )
    assert launch(remote) == 1
    assert "phase=unreachable" in capsys.readouterr().out
    assert (remote.state / "sample.exit_code").read_text() == "124\n"
    assert any("kill-session" in str(r) for r in remote.records("tmux"))


def test_owner_lost_during_unconfirmed_shutdown(
    remote: Remote,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail(*_args: object, **_kwargs: object) -> transport.Reading:
        remote.file(".owner", "new-owner\n")
        message = "lost poll reply"
        raise ssh.TransportError(message)

    mocker.patch.object(transport, "read", autospec=True, side_effect=fail)
    assert launch(remote) == 1
    assert "not owner" in capsys.readouterr().err
    assert not metadata.metadata_path("sample").exists()
    assert not any("kill-session" in str(r) for r in remote.records("tmux"))


def test_unsandboxed_unconfirmed_reports_sandbox(
    remote: Remote,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    original = transport.call

    def lost_reply(
        config: model.Settings,
        host: model.Host,
        command: tuple[str, ...],
        stdin: transport.Stdin | None = None,
        *,
        timeout: float = 30,
    ) -> str:
        reply = original(config, host, command, stdin, timeout=timeout)
        if "new-session" in command[2]:
            message = "lost start reply"
            raise ssh.TransportError(message)
        return reply

    mocker.patch.object(transport, "call", autospec=True, side_effect=lost_reply)
    assert launch(remote, "--account", "ops", "--unsandboxed", "o/r#1") == 75
    assert capsys.readouterr().out == (
        "sample: launch unconfirmed host=example-linux phase=unreachable"
        " sandbox=none authorized_by=o/r#1\n"
    )
