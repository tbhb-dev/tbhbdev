"""The forced-command protocol uses only disposable state and fake accounts."""

import io
import json
import os
import pwd
from pathlib import Path
from types import SimpleNamespace

import pytest
from runfile_fixtures import agent_suffix_case as agent_suffix_case  # noqa: PLC0414

from tbhbdev.agent import build_info, process_group, runfiles, ssh_serve
from tbhbdev.agent.decisions.run_state import Group
from tbhbdev.testing.builders.agent_host_example import build_provenance


@pytest.fixture(autouse=True)
def isolated(
    monkeypatch: pytest.MonkeyPatch, isolated_agent_home: None, agent_suffix_case: None
) -> None:
    del isolated_agent_home, agent_suffix_case
    monkeypatch.setattr(pwd, "getpwuid", account)


@pytest.mark.parametrize(
    "command",
    [
        None,
        "",
        " ",
        "run-host",
        "result",
        "kill",
        "sh x",
        "result x extra",
        "result x;",
        "result x ;",
        "result x && true",
        "result `x`",
        "result $(x)",
        "result 'x",
        "result ../x",
        "result " + "x" * 65,
    ],
)
def test_refused(
    command: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if command is None:
        monkeypatch.delenv("SSH_ORIGINAL_COMMAND", raising=False)
    else:
        monkeypatch.setenv("SSH_ORIGINAL_COMMAND", command)
    assert ssh_serve.main([], "ssh-serve") == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.startswith("ssh-serve: refused: ")
    assert list(Path.cwd().rglob("*.request.json")) == []


@pytest.mark.parametrize("command", ["result x", "kill x"])
def test_wrong_account(
    command: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", command)
    monkeypatch.setattr(pwd, "getpwuid", other_account)
    assert ssh_serve.main([], "agent ssh-serve") == 2
    assert capsys.readouterr().err == "ssh-serve: refused: requires agent account\n"


@pytest.mark.parametrize("command", ["result", "kill"])
def test_unknown(command: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", f"{command} missing")
    assert ssh_serve.main([], "ssh-serve") == 3


@pytest.mark.parametrize("suffix", [None, "rc", "exit_code"])
def test_result(
    suffix: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    finished = suffix is not None
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "result example")
    files = files_for("example")
    files.write("request.json", "{}")
    files.write("phase", "ended" if finished else "running")
    files.write("log", "".join(f"line {n}\n" for n in range(210)))
    if suffix is not None:
        files.write(suffix, "4\n")
        files.write("out.final", "answer")
        files.write("branch", "agent/example")
        files.write("head", "a" * 40)
        files.write("pr", "github.com/tbhb-dev/tbhbdev#12")
    assert ssh_serve.main([], "ssh-serve") == 0
    assert json.loads(capsys.readouterr().out) == {
        **build_info.identities(),
        "v": 1,
        "name": "example",
        "exit_code": 4 if finished else None,
        "state": "ended" if finished else "running",
        "report": "answer" if finished else None,
        "log_tail": "".join(f"line {n}\n" for n in range(10, 210)),
        "branch": "agent/example" if finished else None,
        "head": "a" * 40 if finished else None,
        "pr": "github.com/tbhb-dev/tbhbdev#12" if finished else None,
    }


@pytest.mark.parametrize("suffix", [None, "rc", "exit_code"])
def test_kill(
    suffix: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    finished = suffix is not None
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "kill example")
    files = files_for("example")
    files.write("request.json", "{}")
    files.write("pgid", json.dumps({"pgid": 98765, "boot": "boot", "start": "start"}))
    if suffix is not None:
        files.write(suffix, "0")
    calls: list[int] = []
    monkeypatch.setattr(process_group, "identity", group_identity)

    def stop(files: runfiles.RunFiles, pid: int, grace: float) -> bool:
        assert files.name == "example"
        assert grace == 0
        calls.append(pid)
        return True

    monkeypatch.setattr(process_group, "stop_owned", stop)
    assert ssh_serve.main([], "ssh-serve") == 0
    assert calls == ([] if finished else [98765])
    assert capsys.readouterr().out == ("already finished\n" if finished else "")


def files_for(name: str) -> runfiles.RunFiles:
    return runfiles.RunFiles(
        runfiles.state_home(Path.home()) / "tbhbdev" / "agent-runs", name
    )


def account(uid: int) -> SimpleNamespace:
    assert uid == os.getuid()
    return SimpleNamespace(pw_name="agent")


def other_account(_uid: int) -> SimpleNamespace:
    return SimpleNamespace(pw_name="other")


def group_identity(pid: int) -> Group:
    return Group(pid, "boot", "start")


def test_local_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    assert ssh_serve.main(["extra"], "ssh-serve") == 2
    assert (
        capsys.readouterr().err
        == "ssh-serve: refused: expected result NAME or kill NAME\n"
    )


def test_plain_login_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SSH_ORIGINAL_COMMAND", raising=False)
    assert ssh_serve.command(["result", "example"]) == ("result", "example")


@pytest.mark.parametrize("owned", [False, True])
def test_kill_refuses_unowned_or_unstoppable(
    owned: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "kill example")
    files = files_for("example")
    files.write("request.json", "{}")
    files.write("pgid", json.dumps({"pgid": 98765, "boot": "boot", "start": "start"}))
    monkeypatch.setattr(
        process_group, "identity", group_identity if owned else absent_group
    )
    monkeypatch.setattr(process_group, "stop_owned", cannot_stop)
    assert ssh_serve.main([], "ssh-serve") == 2
    assert capsys.readouterr().err == (
        "ssh-serve: refused: cannot signal run group\n"
        if owned
        else "ssh-serve: refused: run group identity no longer matches\n"
    )


def absent_group(_pid: int) -> None:
    return None


def cannot_stop(*_args: object) -> bool:
    return False


def test_os_error_is_generic(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "kill example")
    files_for("example").write("request.json", "{}")
    assert ssh_serve.main([], "ssh-serve") == 2
    assert (
        capsys.readouterr().err == "ssh-serve: refused: invalid command or run data\n"
    )


def test_launch_key_constants() -> None:
    assert (
        Path("/Library/Application Support/tbhbdev/agent-launch/id_ed25519")
        == ssh_serve.MACOS_LAUNCH_KEY
    )
    assert Path("/etc/tbhbdev/agent-launch/id_ed25519") == ssh_serve.LINUX_LAUNCH_KEY


def test_result_before_first_phase(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "result example")
    files_for("example").write("request.json", "{}")
    assert ssh_serve.main([], "ssh-serve") == 0
    assert json.loads(capsys.readouterr().out) == {
        **build_info.identities(),
        "v": 1,
        "name": "example",
        "exit_code": None,
        "state": None,
        "report": None,
        "log_tail": "",
        "branch": None,
        "head": None,
        "pr": None,
    }


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("", "expected result NAME or kill NAME"),
        ("result ../x", "invalid run name"),
        ("result 'x", "invalid command or run data"),
    ],
)
def test_command_refusal_reason(
    command: str,
    reason: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", command)
    assert ssh_serve.main([], "ssh-serve") == 2
    assert capsys.readouterr().err == f"ssh-serve: refused: {reason}\n"


@pytest.mark.parametrize("verb", ["run-host", "preflight"])
def test_refuses_start_words(
    verb: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", f"{verb} example")
    body = io.BytesIO(b'{"v":1,"request":{}}')
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(body))

    assert ssh_serve.main([], "ssh-serve") == 2
    assert capsys.readouterr() == (
        "",
        "ssh-serve: refused: expected result NAME or kill NAME\n",
    )
    assert body.tell() == 0
    files = files_for("example")
    assert not files.path("request.json").exists()
    assert not files.path("owner").exists()


def test_missing_account_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def missing(_uid: int) -> None:
        raise KeyError

    monkeypatch.setattr(pwd, "getpwuid", missing)
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "result example")
    assert ssh_serve.main([], "ssh-serve") == 2
    assert (
        capsys.readouterr().err == "ssh-serve: refused: invalid command or run data\n"
    )


def test_invalid_group_data_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "kill example")
    files = files_for("example")
    files.write("request.json", "{}")
    files.write("pgid", "[]")
    assert ssh_serve.main([], "ssh-serve") == 2
    assert (
        capsys.readouterr().err == "ssh-serve: refused: invalid command or run data\n"
    )


def test_missing_command_reports_invalid_data(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("SSH_ORIGINAL_COMMAND", raising=False)
    assert ssh_serve.main([], "ssh-serve") == 2
    assert capsys.readouterr().err == (
        "ssh-serve: refused: invalid command or run data\n"
    )


def test_default_state_directory_is_canonical(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "result example")
    expected = Path.home() / ".local" / "state" / "tbhbdev" / "agent-runs"
    files_for("example").write("request.json", "{}")

    def result(files: runfiles.RunFiles) -> int:
        assert files.root == expected
        assert files.name == "example"
        return 0

    monkeypatch.setattr(ssh_serve, "result", result)
    assert ssh_serve.main([], "ssh-serve") == 0


@pytest.mark.parametrize("present", [False, True])
def test_result_reports_build_provenance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    present: bool,
) -> None:
    expected = build_provenance(tmp_path, monkeypatch, present=present)
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "result example")
    files_for("example").write("request.json", "{}")
    assert ssh_serve.main([], "ssh-serve") == 0
    data = json.loads(capsys.readouterr().out)
    assert {key: data[key] for key in expected} == expected
