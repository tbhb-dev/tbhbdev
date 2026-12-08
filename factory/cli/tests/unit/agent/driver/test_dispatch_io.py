"""Exercise coordinator dispatch through fake tools and run records."""

from argparse import Namespace
from typing import TYPE_CHECKING

import pytest
from agent_cli_example import run_agent
from driver_scenarios import CONFIG, command, launch, set_clock

from tbhbdev import version
from tbhbdev.agent import process_group, runfiles, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.decisions.run_state import Group
from tbhbdev.agent.driver import dispatch, metadata
from tbhbdev.install import version_check
from tbhbdev.support import ssh

if TYPE_CHECKING:
    from pathlib import Path

    from agent_driver_example import Remote
    from pytest_mock import MockerFixture

    from tbhbdev.agent.model import Host


@pytest.mark.parametrize(
    ("rc", "launched", "expected"),
    [
        (200, False, (200, "refused", "slot-full")),
        (201, False, (201, "refused", "reserve")),
        (200, True, (1, "failed", None)),
        (201, True, (1, "failed", None)),
        (1, False, (1, "failed", None)),
        (0, True, (0, "ok", None)),
    ],
)
def test_exec_dispatch_records_outcome(
    remote: Remote,
    mocker: MockerFixture,
    rc: int,
    launched: bool,
    expected: tuple[int, str, str | None],
) -> None:
    records = {"exit_code": f"{rc}\n"}
    if launched:
        records["launched"] = ""
    remote.configure(launch=records)
    attributes = mocker.patch.object(dispatch.telemetry, "attributes", autospec=True)

    exit_status, outcome, reason = expected
    assert launch(remote) == exit_status
    if launched:
        assert (remote.state / "sample.exit_code").read_text() == f"{rc}\n"
    wanted = {"tbhb.agent.outcome": outcome}
    if reason is not None:
        wanted["tbhb.agent.reason"] = reason
    attributes.assert_called_with(**wanted)


def test_send_refuses_unknown_run(
    remote: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    assert command("send", "hello") == 1
    assert "sample: unknown run" in capsys.readouterr().err
    assert remote.records("ssh") == []


@pytest.mark.usefixtures("isolated_home")
def test_send_explicit_claude_needs_no_config(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert command("send", "--harness", "claude", "hello") == 1
    assert capsys.readouterr().err == "Claude delivery is not built\n"


@pytest.mark.parametrize("verb", ["status", "wait", "keep", "kill", "log", "diff"])
def test_verbs_without_remote_run_directory(
    remote: Remote,
    capsys: pytest.CaptureFixture[str],
    verb: str,
) -> None:
    assert launch(remote) == 0
    remote.configure(session=False)
    remote.state.rename(remote.root / "saved-run-files")
    capsys.readouterr()
    assert command(verb) == 1
    assert "not owner" in capsys.readouterr().err
    assert not metadata.metadata_path("sample").exists()
    assert not remote.state.exists()


@pytest.mark.usefixtures("remote")
def test_status_without_local_run_metadata(
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = metadata.metadata_path("sample")
    path.parent.mkdir(parents=True)
    assert command("status") == 1
    assert "unknown run; local record absent" in capsys.readouterr().err
    assert command("wait") == 1
    assert str(path) in capsys.readouterr().err


def _launching() -> runfiles.RunFiles:
    files = runfiles.RunFiles(metadata.directory(), "sample")
    files.write("request.json", "{}")
    files.path("run.lock").touch()
    return files


@pytest.mark.usefixtures("remote")
def test_launching_run_without_local_record(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    files = _launching()

    assert command("status") == 0
    assert "phase=launching" in capsys.readouterr().out
    assert command("kill") == 1
    assert "no process group recorded, lock not held" in capsys.readouterr().err
    with runfiles.locked(files.path("run.lock")):
        assert command("clean", "--force") == 1
        assert "run is running" in capsys.readouterr().err
        assert command("kill") == 1
        assert "timed out waiting" in capsys.readouterr().err
        set_clock(monkeypatch, lambda: 0, lambda _: files.write("exit_code", "1\n"))
        assert command("kill") == 0
        assert "already finished" in capsys.readouterr().out


def _setup_record() -> runfiles.RunFiles:
    """A launching run whose group record is the setup worker's."""
    files = _launching()
    files.write("pgid", '{"pgid": 1234, "boot": "current", "start": "123"}')
    files.write("phase", "shims")
    return files


@pytest.mark.usefixtures("remote")
def test_kill_waits_past_the_setup_record_for_the_harness_group(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    files = _setup_record()
    # The setup worker's group is gone; any use of its record would fail.

    identity = mocker.patch.object(
        process_group,
        "identity",
        autospec=True,
        return_value=Group(4321, "current", "7"),
    )
    stop = mocker.patch.object(
        process_group, "stop_owned", autospec=True, return_value=True
    )
    ticks = iter(range(100))

    def harness_starts(_: float) -> None:
        files.write("pgid", '{"pgid": 4321, "boot": "current", "start": "7"}')
        files.write("launched", "\n")

    with runfiles.locked(files.path("run.lock")):
        set_clock(monkeypatch, lambda: next(ticks) / 10, harness_starts)
        assert command("kill") == 0
    assert capsys.readouterr().err == ""
    assert stop.call_args.args[1:] == (4321, 0)
    identity.assert_called_once_with(4321)


@pytest.mark.usefixtures("remote")
def test_kill_times_out_when_only_the_setup_record_exists(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    files = _setup_record()
    ticks = iter(range(1000))

    with runfiles.locked(files.path("run.lock")):
        set_clock(monkeypatch, lambda: next(ticks) * 10)
        assert command("kill") == 1
    assert "timed out waiting for a process group" in capsys.readouterr().err


@pytest.mark.usefixtures("remote")
def test_running_run_without_local_record(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    files = runfiles.RunFiles(metadata.directory(), "sample")
    files.write("pgid", '{"pgid": 1234, "boot": "current", "start": "123"}')
    files.write("phase", "running")
    identity = mocker.patch.object(
        process_group,
        "identity",
        autospec=True,
        side_effect=[Group(1234, "current", "456"), Group(1234, "current", "123")],
    )
    stop = mocker.patch.object(
        process_group, "stop_owned", autospec=True, return_value=True
    )

    assert command("status") == 0
    status = capsys.readouterr().out
    assert "phase=running" in status
    assert "local record absent" in status
    assert command("kill") == 1
    assert "run group identity no longer matches" in capsys.readouterr().err
    stop.assert_not_called()

    assert command("kill") == 0
    identity.assert_called_with(1234)
    assert stop.call_args.args[0].name == "sample"
    assert stop.call_args.args[1:] == (1234, 0)
    mocker.patch.object(process_group, "alive", autospec=True, return_value=True)
    assert command("clean", "--force") == 1
    assert "run is running" in capsys.readouterr().err
    files.write("pgid", '{"pgid": 0, "boot": "current", "start": "123"}')
    stop.reset_mock()
    assert command("kill") == 1
    assert "invalid run group ID" in capsys.readouterr().err
    stop.assert_not_called()


@pytest.mark.usefixtures("remote")
def test_ended_run_without_local_record(capsys: pytest.CaptureFixture[str]) -> None:
    files = runfiles.RunFiles(metadata.directory(), "sample")
    files.write("exit_code", "4\n")
    files.write("audit.json", "{}")
    files.write("launched", "\n")
    files.write("log", "review finished\n")

    assert command("status") == 0
    assert "phase=ended exit_code=4" in capsys.readouterr().out
    assert command("kill") == 0
    assert "already finished" in capsys.readouterr().out
    files.write("keep", "")
    assert command("status") == 0
    assert "phase=kept exit_code=4" in capsys.readouterr().out
    assert command("clean") == 1
    files.path("keep").unlink()
    trash = files.root / "trash"
    trash.symlink_to(files.root)
    assert command("clean", "--force") == 1
    assert "not a plain directory" in capsys.readouterr().err
    trash.unlink()
    assert command("clean", "--force") == 0
    output = capsys.readouterr().out
    for suffix in ("audit.json", "launched", "log", "exit_code"):
        assert f"sample.{suffix}" in output
    assert not list(files.root.glob("sample.*"))
    assert command("clean", "--force") == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "verb", ["kill", "wait", "clean", "status", "keep", "log", "diff"]
)
def test_failed_transfer_cannot_control_other_owner(
    remote: Remote,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    verb: str,
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        remote.file(".owner", "another-owner\n")
        remote.file(".exit_code", "0\n")
        message = "transfer failed"
        raise ssh.TransportError(message)

    mocker.patch.object(transport, "stream", autospec=True, side_effect=fail)
    assert launch(remote) == 1
    assert not metadata.metadata_path("sample").exists()
    archived = next((metadata.directory() / "trash").glob("*/sample.json"))
    metadata.metadata_path("sample").write_bytes(archived.read_bytes())
    before = {p.name: p.read_bytes() for p in remote.state.iterdir()}
    capsys.readouterr()
    assert command(verb) == 1
    assert "not owner" in capsys.readouterr().err
    assert not metadata.metadata_path("sample").exists()
    assert {p.name: p.read_bytes() for p in remote.state.iterdir()} == before
    assert not remote.records("tmux")


@pytest.mark.parametrize("verb", ["status", "kill", "clean", "log", "diff"])
def test_unsandboxed_run_verbs(
    remote: Remote,
    capsys: pytest.CaptureFixture[str],
    verb: str,
) -> None:
    assert launch(remote, "--account", "ops", "--unsandboxed", "o/r#1") == 0
    capsys.readouterr()
    if verb in {"kill", "clean"}:
        remote.configure(session=False)
        remote.file(".exit_code", "0")
    if verb in {"log", "diff"}:
        remote.file(".out.final", "verdict\n")
    assert command(verb, *(["--force"] if verb == "clean" else [])) == 0
    output = capsys.readouterr()
    if verb == "status":
        assert "sandbox=none authorized_by=o/r#1" in output.out
    if verb == "clean":
        assert not metadata.metadata_path("sample").exists()
    if verb == "kill":
        assert any("kill-session" in str(call) for call in remote.records("tmux"))


def test_heal_verb_syncs_reports_failures_and_rejects_unknown_host(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    head, old = "a" * 40, f"tbhbdev 0 ({'b' * 40})"
    new = f"tbhbdev 0 ({head})"
    versions = {"example-linux": old, "example-macos": new}
    scripts: list[tuple[str, str]] = []
    fail_install = False

    def shell(_s: object, target: Host, script: str, *_a: object, **_k: object) -> str:
        scripts.append((target.name, script))
        if script.endswith("--version"):
            return versions[target.name]
        if script.endswith("host repair"):
            return ""
        if fail_install:
            msg = "SSH down"
            raise ssh.TransportError(msg)
        versions[target.name] = new
        return f"{'b' * 40} {head} ok 0.1s"

    mocker.patch.object(
        agent_settings, "load", autospec=True, side_effect=lambda: CONFIG
    )
    mocker.patch.object(version, "line", autospec=True, side_effect=lambda: new)
    mocker.patch.object(version_check, "latest", autospec=True, return_value=head)
    mocker.patch.object(transport, "shell", autospec=True, side_effect=shell)
    no_call = mocker.patch.object(
        transport,
        "stream",
        autospec=True,
        side_effect=AssertionError("unexpected launch"),
    )
    assert run_agent(["heal", "example-linux", "example-macos"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"example-linux: before {old}",
        f"example-linux: after {new}",
        f"example-macos: before {new}",
        f"example-macos: after {new}",
    ]
    assert [n for n, s in scripts if not s.endswith(("--version", "host repair"))] == [
        "example-linux"
    ]
    assert [n for n, s in scripts if s.endswith("host repair")] == [
        "example-linux",
        "example-macos",
    ]
    no_call.assert_not_called()
    versions["example-linux"], fail_install = old, True
    assert run_agent(["heal", "example-linux", "example-macos"]) == 1
    assert capsys.readouterr().out.splitlines() == [
        f"example-linux: before {old}",
        "example-linux: heal failed: SSH down",
        f"example-macos: before {new}",
        f"example-macos: after {new}",
    ]
    assert run_agent(["heal", "example-macos", "missing", "example-macos"]) == 1
    assert capsys.readouterr().out.splitlines() == [
        f"example-macos: before {new}",
        f"example-macos: after {new}",
        "missing: heal failed: host 'missing' isn't configured",
        f"example-macos: before {new}",
        f"example-macos: after {new}",
    ]


STOP_CONFIGS = {
    "no config file": None,
    "no operator section": '[agent]\nname = "example"\n',
    "operator section": '[operator]\nstate_dir = "/var/lib/example/state"\n',
    "empty operator section": "[operator]\n",
}


@pytest.fixture(params=list(STOP_CONFIGS))
def stop_config(request: pytest.FixtureRequest, config_file: Path) -> None:
    text = STOP_CONFIGS[request.param]
    if text is not None:
        config_file.write_text(text)


@pytest.mark.usefixtures("stop_config")
def test_exec_refuses_while_the_stop_switch_exists(
    stop_switch: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    attributes = mocker.patch.object(dispatch.telemetry, "attributes", autospec=True)
    ran = mocker.patch.object(dispatch, "execute", autospec=True, return_value=0)
    args = Namespace(verb="exec")
    stop_switch.parent.mkdir()
    stop_switch.touch()
    assert dispatch.dispatch(CONFIG, args) == 1
    assert f"remove {stop_switch}" in capsys.readouterr().err
    attributes.assert_called_once_with(
        **{"tbhb.agent.outcome": "refused", "tbhb.agent.reason": "factory-stopped"}
    )
    ran.assert_not_called()
    stop_switch.unlink()
    assert dispatch.dispatch(CONFIG, args) == 0
    ran.assert_called_once()


@pytest.mark.usefixtures("stop_config")
def test_exec_runs_without_the_stop_switch(
    stop_switch: Path, mocker: MockerFixture
) -> None:
    assert not stop_switch.parent.exists()
    ran = mocker.patch.object(dispatch, "execute", autospec=True, return_value=0)
    assert dispatch.dispatch(CONFIG, Namespace(verb="exec")) == 0
    ran.assert_called_once()


def test_exec_refuses_when_the_stop_switch_cannot_be_read(
    stop_switch: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    attributes = mocker.patch.object(dispatch.telemetry, "attributes", autospec=True)
    ran = mocker.patch.object(dispatch, "execute", autospec=True, return_value=0)
    stop_switch.parent.write_text("a file, so the switch's folder is not one")
    assert dispatch.dispatch(CONFIG, Namespace(verb="exec")) == 1
    assert "can't be read" in capsys.readouterr().err
    attributes.assert_called_once_with(
        **{"tbhb.agent.outcome": "refused", "tbhb.agent.reason": "factory-stopped"}
    )
    ran.assert_not_called()
