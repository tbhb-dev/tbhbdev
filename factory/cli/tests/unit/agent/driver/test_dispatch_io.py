"""Exercise coordinator dispatch through fake tools and run records."""

import json
import os
from typing import TYPE_CHECKING

import pytest

from tbhbdev import version
from tbhbdev.agent import metadata, process_group, runfiles, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.decisions.run_state import Group
from tbhbdev.agent.driver import dispatch, reviews
from tbhbdev.agent.launch import ship
from tbhbdev.install import version_check
from tbhbdev.support import ssh
from tbhbdev.testing.builders.driver_scenarios import CONFIG, set_clock
from tbhbdev.testing.fixtures.agent_cli_example import command, launch, run_agent

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

    from tbhbdev.agent.model import Host
    from tbhbdev.testing.builders.agent_driver import Remote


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


@pytest.mark.parametrize("verb", ["status", "collect", "log", "diff", "clean"])
def test_an_old_run_is_found_in_its_month_folder_without_reading_others(
    remote: Remote, capsys: pytest.CaptureFixture[str], mocker: MockerFixture, verb: str
) -> None:
    assert launch(remote) == 0
    remote.configure(session=False)
    remote.file(".exit_code", "0\n")
    path = metadata.metadata_path("sample")
    os.utime(path, (0, 0))
    assert reviews.recorded_runs(CONFIG) == []
    month = metadata.directory() / "ended.d/1970-01"
    assert [entry.name for entry in month.iterdir()] == ["sample.json"]
    (month / "other.json").write_text("{")
    capsys.readouterr()

    assert launch(remote) == 1
    assert "run metadata already exists" in capsys.readouterr().err
    read = mocker.spy(metadata, "read_record")
    assert command(verb, *(["--force"] if verb == "clean" else [])) == 0
    read.assert_called_once_with(CONFIG, month / "sample.json")
    if verb == "clean":
        # The name is free again.
        assert not metadata.find("sample").exists()
        assert list((metadata.directory() / "trash").glob("*/sample.json"))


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


@pytest.mark.parametrize(
    "case", [("shims", False), ("handoff", True), ("running", True)]
)
@pytest.mark.usefixtures("remote")
def test_kill_waits_past_the_setup_record_for_the_harness_group(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, bool],
) -> None:
    files = _setup_record()
    files.write("phase", case[0])
    if case[1]:
        files.write("launched", "\n")
    # The setup worker's group is gone; any use of its record would fail.

    identity = mocker.patch.object(
        process_group,
        "identity",
        autospec=True,
        side_effect=[None] * (case[0] == "running") + [Group(4321, "current", "7")],
    )
    stop = mocker.patch.object(
        process_group, "stop_owned", autospec=True, return_value=True
    )
    ticks = iter(range(100))

    def harness_starts(_: float) -> None:
        files.write("pgid", '{"pgid": 4321, "boot": "current", "start": "7"}')
        files.write("phase", "running")
        files.write("launched", "\n")

    with runfiles.locked(files.path("run.lock")):
        set_clock(monkeypatch, lambda: next(ticks) / 10, harness_starts)
        assert command("kill") == 0
    assert capsys.readouterr().err == ""
    assert files.path("stop").is_file()
    assert stop.call_args.args[1:] == (4321, 0)
    expected = [1234, 4321] if case[0] == "running" else [4321]
    assert [c.args[0] for c in identity.call_args_list] == expected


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
    files.write("pr", "none\n")
    files.write("exit_producer", "wrapper\n")
    assert command("status", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {
        "run": "sample",
        "phase": "running",
        "exit_code": "unknown",
        "branch": None,
        "pr": "none",
        "publication": None,
        "exit_producer": "wrapper",
    }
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

    mocker.patch.object(ship, "send", autospec=True, side_effect=fail)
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
        ship,
        "send",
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


@pytest.mark.usefixtures("stop_config")
def test_launch_refuses_while_the_stop_switch_exists(
    stop_switch: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    attributes = mocker.patch.object(dispatch.telemetry, "attributes", autospec=True)
    stop_switch.parent.mkdir()
    stop_switch.touch()
    assert dispatch.refuse_while_stopped() == 1
    assert f"remove {stop_switch}" in capsys.readouterr().err
    attributes.assert_called_once_with(
        **{"tbhb.agent.outcome": "refused", "tbhb.agent.reason": "factory-stopped"}
    )
    stop_switch.unlink()
    assert dispatch.refuse_while_stopped() is None


@pytest.mark.usefixtures("stop_config")
def test_launch_runs_without_the_stop_switch(stop_switch: Path) -> None:
    assert not stop_switch.parent.exists()
    assert dispatch.refuse_while_stopped() is None


def test_launch_refuses_when_the_stop_switch_cannot_be_read(
    stop_switch: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    attributes = mocker.patch.object(dispatch.telemetry, "attributes", autospec=True)
    stop_switch.parent.write_text("a file, so the switch's folder is not one")
    assert dispatch.refuse_while_stopped() == 1
    assert "can't be read" in capsys.readouterr().err
    attributes.assert_called_once_with(
        **{"tbhb.agent.outcome": "refused", "tbhb.agent.reason": "factory-stopped"}
    )
