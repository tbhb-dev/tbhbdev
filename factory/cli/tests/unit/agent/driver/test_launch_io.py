"""Exercise coordinator launch through fake tools and run records."""

import json
import re
import subprocess
import time
from importlib.metadata import PathDistribution
from typing import TYPE_CHECKING, cast
from uuid import UUID

import pytest

from tbhbdev import secrets, userconfig, version
from tbhbdev.agent import cli_bundle, metadata, model, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.decisions.cli_bundle import pack
from tbhbdev.agent.driver import launch as coordinator
from tbhbdev.agent.driver import version_heal
from tbhbdev.agent.launch import ship, usage
from tbhbdev.agent.model import Invalid
from tbhbdev.support import ssh
from tbhbdev.testing.builders import driver_scenarios
from tbhbdev.testing.builders.agent_driver import (
    Remote,
    setup,
)
from tbhbdev.testing.builders.driver_scenarios import COMMIT, CONFIG, arguments
from tbhbdev.testing.fixtures.agent_cli_example import command, launch, run_agent

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager
    from pathlib import Path

    from pytest_mock import MockerFixture


def test_default_launch_sends_unsandboxed_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    remote = setup(tmp_path, monkeypatch)
    mocker.patch.object(
        agent_settings, "load", autospec=True, side_effect=lambda: CONFIG
    )
    assert launch(remote) == 0
    wire = json.loads((remote.state / "sample.request.json").read_text())
    assert wire["unsandboxed"] is True
    assert wire["authorized_by"] is None


DNS_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")


def test_launch_records_id_name_and_slug(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    remote = setup(tmp_path, monkeypatch)
    mocker.patch.object(
        agent_settings, "load", autospec=True, side_effect=lambda: CONFIG
    )
    assert launch(remote) == 0
    record = json.loads(metadata.metadata_path("sample").read_text())
    assert UUID(record["run_id"]).version == 7
    assert record["run_name"] == "sample"
    assert record["run_slug"] == coordinator.run_slug("sample", record["run_id"])
    assert record["run_slug"].startswith("sample-")


@pytest.mark.parametrize(
    ("name", "short"),
    [("Sample_Run", "sample-run"), ("_", "run"), ("a" * 64, "a" * 54)],
)
def test_slug_is_a_dns_label(name: str, short: str) -> None:
    run_id = "01890a5d-ac96-774b-bcce-b302099a8057"
    slug = coordinator.run_slug(name, run_id)
    assert slug == f"{short}-099a8057"
    assert DNS_LABEL.fullmatch(slug)
    assert len(slug) <= 63


def test_slug_differs_for_ids_in_one_millisecond() -> None:
    first = "01890a5d-ac96-774b-bcce-b302099a8057"
    second = "01890a5d-ac96-7c01-8a3f-5e11d2c4f6b9"
    assert coordinator.run_slug("sample", first) == "sample-099a8057"
    assert coordinator.run_slug("sample", second) == "sample-d2c4f6b9"


def fake_installation(
    remote: Remote,
    mocker: MockerFixture,
    build: str,
) -> tuple[str | None, str | None]:
    package = remote.root / "tbhbdev"
    dist_info = remote.root / "tbhbdev-0.dist-info"
    other_info = remote.root / "example-1.dist-info"
    direct_url = (
        {"url": "file:///example", "dir_info": {"editable": True}}
        if build == "editable"
        else {"vcs_info": {"commit_id": COMMIT}}
    )
    package_files = {f"{package.name}/cli.py": b"# CLI\n"}
    dist_files = {
        f"{dist_info.name}/METADATA": b"Name: tbhbdev\nVersion: 0\n",
        f"{dist_info.name}/direct_url.json": json.dumps(direct_url).encode(),
    }
    files = {
        **dist_files,
        f"{other_info.name}/METADATA": b"Name: example\nVersion: 1\n",
    }
    if build != "missing-package":
        files.update(package_files)
        files[f"{package.name}/old.pyc"] = b"cache"
        files[f"{package.name}/__pycache__/cached"] = b"cache"
    for name, content in files.items():
        path = remote.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    installed = PathDistribution(dist_info)
    mocker.patch.object(cli_bundle, "PACKAGE", autospec=False, new=package)
    mocker.patch.object(
        version.metadata, "distribution", autospec=True, return_value=installed
    )
    mocker.patch.object(
        version.metadata,
        "distributions",
        autospec=True,
        side_effect=lambda: [installed, PathDistribution(other_info)],
    )
    remote.configure(version=version.line())
    if build != "commit":
        return None, None
    pins = {"example": "example==1"}
    _, digest = pack(package_files, dist_files, identity=COMMIT, distributions=pins)
    return COMMIT, digest


def test_an_unexpected_pack_error_is_not_suppressed(
    remote: Remote, mocker: MockerFixture
) -> None:
    def broken() -> tuple[bytes, str, str]:
        message = "unexpected"
        raise RuntimeError(message)

    mocker.patch.object(cli_bundle, "installed", autospec=True, side_effect=broken)
    with pytest.raises(RuntimeError, match="unexpected"):
        launch(remote)


STEER_ERROR = "exec --steer requires a Codex build without --schema"


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (("--ref", "main"), "--ref applies only to a review or read run"),
        (("--repo", "bare"), "must be org/repo"),
        (("--host", "missing"), "host 'missing' isn't configured"),
        (("--account", "missing"), "account 'missing' isn't one"),
        (("--claude-profile", "primary"), "applies only to a claude run"),
        (
            (
                "--harness",
                "claude",
                "--reason",
                "example",
                "--claude-source",
                "Missing",
            ),
            "capacity source 'Missing' isn't defined",
        ),
        (("--harness", "claude"), "reason is required"),
        (("--unsandboxed", "bad"), "request authorized_by must be"),
        (("--harness", "agy"), "agy requires a gemini-*"),
        (("--model", "bad model"), "model must match"),
        (("--effort", "bad effort"), "effort must match"),
        (("--steer", "--harness", "claude"), STEER_ERROR),
        (("--steer", "--profile", "review"), STEER_ERROR),
        (("--steer", "--schema", "schema.json"), STEER_ERROR),
    ],
)
def test_checks_before_ssh(
    remote: Remote,
    capsys: pytest.CaptureFixture[str],
    options: tuple[str, ...],
    message: str,
) -> None:
    assert launch(remote, *options) == 1
    assert message in capsys.readouterr().err
    assert remote.records("ssh") == []


def test_reused_name(remote: Remote, capsys: pytest.CaptureFixture[str]) -> None:
    assert launch(remote) == 0
    before = remote.records("ssh")
    assert launch(remote) == 1
    assert (
        "run metadata already exists. Run `tbhbdev agent clean --force sample`"
        in capsys.readouterr().err
    )
    assert remote.records("ssh") == before


def test_refuse_live_duplicate_build(
    remote: Remote,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    fake_installation(remote, mocker, "commit")
    userconfig.path().parent.mkdir(parents=True, exist_ok=True)
    userconfig.path().write_text('[scan]\nconfig = "vault/item/scan"\n')
    scan = '[[rules]]\nid = "tbhb-private-canary"\n'

    def read(_ref: str, **_kwargs: object) -> str:
        return scan

    mocker.patch.object(secrets, "read", autospec=True, side_effect=read)
    args = ["launch", *arguments(remote)[1:]]
    run_agent(args)
    assert metadata.metadata_path("sample").exists()
    args[-2] = "second"
    assert run_agent(args) == 1
    assert (
        "second: run sample already runs brief brief and hasn't ended"
        in capsys.readouterr().err
    )
    assert not metadata.metadata_path("second").exists()


def test_six_minutes_of_waiting_for_other_launches_do_not_end_in_not_owner(
    remote: Remote, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    now = [0.0]
    driver_scenarios.set_clock(monkeypatch, lambda: now[0])
    launch_lock = metadata.launch_lock

    def busy_lock() -> AbstractContextManager[None]:
        now[0] += 360
        return launch_lock()

    mocker.patch.object(metadata, "launch_lock", autospec=True, side_effect=busy_lock)
    assert launch(remote) == 0
    assert metadata.metadata_path("sample").exists()


@pytest.mark.parametrize("name", ["../bad", "-bad", "a b", "a" * 65, ""])
def test_bad_name(
    remote: Remote, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    args = arguments(remote)
    args[-2] = name
    assert run_agent(args) in (1, 2)
    assert remote.records("ssh") == []
    assert capsys.readouterr().err


@pytest.mark.parametrize("flag", ["--expect-commit", "--no-expect-commit"])
def test_exec_refuses_commit_flags_on_a_review(
    remote: Remote, capsys: pytest.CaptureFixture[str], flag: str
) -> None:
    assert launch(remote, "--profile", "review", "--ref", COMMIT, flag) == 1
    assert (
        "request expect_commit applies only to a build run" in capsys.readouterr().err
    )
    assert remote.records("ssh") == []


@pytest.mark.parametrize(
    ("flag", "required"), [("--expect-commit", True), ("--no-expect-commit", False)]
)
def test_exec_accepts_explicit_commit_policy(
    remote: Remote, flag: str, *, required: bool
) -> None:
    assert launch(remote, flag) == 0
    data = json.loads((remote.state / "sample.request.json").read_text())
    assert data["expect_commit"] is required


@pytest.mark.parametrize(
    "options", [(), ("--claude-source", "Primary"), ("--claude-profile", "PRIMARY")]
)
def test_claude_case(
    remote: Remote, options: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        launch(remote, "--harness", "claude", "--reason", "example-gap", *options) == 0
    )
    assert (
        json.loads((remote.state / "sample.request.json").read_text())["claude_profile"]
        == "primary"
    )
    assert command("send", "hello") == 1
    errors = capsys.readouterr().err
    assert "Claude delivery is not built" in errors
    assert ("is deprecated" in errors) == ("--claude-profile" in options)


def test_agy_review_uses_the_review_timeout(remote: Remote) -> None:
    remote.configure(refs=f"{COMMIT}\ttopic\n")
    options = ("--harness", "agy", "--model", "gemini-example")
    assert launch(remote, *options, "--profile", "review", "--ref", "topic") == 0
    record = json.loads((remote.state / "sample.request.json").read_text())
    assert record["timeout"] == 900


def test_exec_refuses_agy_at_the_account_quota_limit(
    remote: Remote, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
) -> None:
    now = time.time()
    reset = now + 1800
    expected_reset = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(reset))
    window = usage.AgyWindow("5h", "gemini", 0.97, reset, now)
    read = mocker.patch.object(
        usage, "read_agy_usage", autospec=True, return_value=(window,)
    )

    options = ("--harness", "agy", "--model", "gemini-example", "--account", "ops")
    assert launch(remote, *options) == 1
    read.assert_called_once_with("ops")
    assert expected_reset in capsys.readouterr().err
    assert not (remote.state / "sample.request.json").exists()


@pytest.mark.parametrize(
    ("options", "timeout"),
    [
        (("--account", "ops", "--unsandboxed", "o/r#1"), None),
        (("--harness", "agy", "--model", "gemini-example"), 3600),
        (("--harness", "agy", "--allow-non-gemini", "--timeout", "1h"), 3600),
        (
            (
                *("--harness", "agy", "--model", "gemini-example"),
                *("--profile", "build", "--timeout", "5m"),
            ),
            300,
        ),
    ],
)
def test_request_options(
    remote: Remote, options: tuple[str, ...], timeout: int | None
) -> None:
    assert launch(remote, *options) == 0
    record = json.loads((remote.state / "sample.request.json").read_text())
    assert record["timeout"] == timeout
    if "--account" in options:
        assert record["account"] == "ops"
        assert record["unsandboxed"] is True
        assert record["authorized_by"] == "o/r#1"
        assert "-l', 'ops'" in str(remote.records("ssh")[0]["args"])


def test_explicit_codex_harness(remote: Remote) -> None:
    assert launch(remote, "--harness", "codex") == 0


def test_exec_launches_when_driver_is_one_commit_behind_main(
    remote: Remote,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    driver, main = "a" * 40, "b" * 40
    version_line = f"tbhbdev 0 ({driver})"
    mocker.patch.object(
        version, "line", autospec=True, side_effect=lambda: version_line
    )
    mocker.patch.object(
        version_heal,
        "read_origin",
        autospec=True,
        return_value=(0, f"{main}\trefs/heads/main\n"),
    )
    remote.configure(version=f"tbhbdev 0 ({main})")
    original = transport.shell

    def shell(
        config: model.Settings,
        host: model.Host,
        script: str,
        stdin: transport.Stdin | None = None,
        *,
        timeout: float = 30,
    ) -> str:
        if "#subdirectory=factory/cli" in script:
            if f"@{driver}#subdirectory=factory/cli" not in script:
                return "unknown unknown failed 0.0s\ninstall failed\n"
            remote.configure(version=version_line)
            return f"{main} {driver} ok 0.1s\n"
        return original(config, host, script, stdin, timeout=timeout)

    mocker.patch.object(transport, "shell", autospec=True, side_effect=shell)
    mocker.patch.object(
        version_heal,
        "_run_isolated",
        autospec=True,
        side_effect=AssertionError("local install"),
    )

    assert launch(remote) == 0
    assert (remote.state / "sample.launched").is_file()
    assert "version mismatch" not in capsys.readouterr().err


@pytest.mark.parametrize("existing", ["session", ".exit_code", ".launched"])
def test_remote_name_collision_preserves_other_run(
    remote: Remote, capsys: pytest.CaptureFixture[str], existing: str
) -> None:
    if existing == "session":
        remote.configure(session=True)
    else:
        remote.file(existing, "other run\n")
    before = {p.name: p.read_bytes() for p in remote.state.iterdir()}
    assert launch(remote) == 1
    assert "collision" in capsys.readouterr().err
    assert {p.name: p.read_bytes() for p in remote.state.iterdir()} == before
    assert not any("kill-session" in str(r) for r in remote.records("tmux"))
    assert not metadata.metadata_path("sample").exists()


@pytest.mark.parametrize("transferred", [True, False])
def test_transfer_error_checks_owner_before_retaining_metadata(
    remote: Remote,
    mocker: MockerFixture,
    transferred: bool,
    capsys: pytest.CaptureFixture[str],
) -> None:
    original = cast("Callable[..., None]", ship.send)

    def fail(*args: object) -> None:
        if transferred:
            original(*args)
        else:
            remote.configure(ssh=[{"rc": 255}])
        message = "lost transfer reply"
        raise ssh.TransportError(message)

    mocker.patch.object(ship, "send", autospec=True, side_effect=fail)
    assert launch(remote) == 75
    assert metadata.metadata_path("sample").exists()
    assert capsys.readouterr() == (
        "sample: launch unconfirmed host=example-linux phase=unreachable\n",
        "",
    )
    assert not any("kill-session" in str(r) for r in remote.records("tmux"))


def test_lost_start_reply_keeps_unreachable_run_reachable(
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
            remote.configure(ssh=[{"rc": 255}])
            message = "lost start reply"
            raise ssh.TransportError(message)
        return reply

    mocker.patch.object(transport, "call", autospec=True, side_effect=lost_reply)
    result = launch(remote)
    assert metadata.metadata_path("sample").exists()
    assert result == 75
    assert capsys.readouterr() == (
        "sample: launch unconfirmed host=example-linux phase=unreachable\n",
        "",
    )
    run = metadata.load(CONFIG, "sample")
    assert (remote.state / "sample.owner").read_text() == run.owner + "\n"
    assert not any("kill-session" in str(r) for r in remote.records("tmux"))
    assert command("status") == 0
    assert "phase=unknown" in capsys.readouterr().out
    remote.file(".exit_code", "7\n")
    remote.configure(session=False)
    assert command("wait") == 7


LOOKUP_COMMIT = "a" * 40
LOOKUP_SCRIPT = """#!/bin/sh
printf '%s\\n' "$PWD" "$@" > "$0.args"
if test -f "$0.fail"; then
    cat "$0.fail" >&2
    exit 128
fi
printf '%s\\trefs/pull/2/head\\n' "$(cat "$0.commit")"
"""


@pytest.fixture
def lookup_git(tmp_path: Path, mocker: MockerFixture) -> Path:
    tool = tmp_path / "git"
    tool.write_text(LOOKUP_SCRIPT)
    tool.chmod(0o755)
    tool.with_name("git.commit").write_text(LOOKUP_COMMIT)

    def executable(_name: str) -> str:
        return str(tool)

    mocker.patch.object(ssh, "executable", autospec=True, side_effect=executable)
    return tool


def test_the_launching_side_lists_the_ref(lookup_git: Path) -> None:
    text = coordinator.listing("example-org/example-repo", "refs/pull/2/head")
    assert text == f"{LOOKUP_COMMIT}\trefs/pull/2/head\n"
    lines = lookup_git.with_name("git.args").read_text().splitlines()
    assert lines[0] == "/"
    assert "credential.helper=!gh auth git-credential" in lines
    assert not any(line.startswith("git@") for line in lines)
    assert lines[-6:] == [
        "ls-remote",
        "--exit-code",
        "--",
        "https://github.com/example-org/example-repo.git",
        "refs/pull/2/head",
        "refs/pull/2/head^{}",
    ]


def test_a_failed_lookup_shows_the_stderr(lookup_git: Path) -> None:
    lookup_git.with_name("git.fail").write_text(
        "Warning: Permanently added 'github.com' to the list of known hosts.\n"
        "remote: Repository not found.\n"
    )
    with pytest.raises(Invalid) as caught:
        coordinator.listing("example-org/example-repo", "refs/pull/2/head")
    message = str(caught.value)
    assert message.startswith("ref lookup failed (128): ")
    assert "Repository not found." in message


def test_a_slow_lookup_times_out(mocker: MockerFixture) -> None:
    def hang(*_args: object, **_kwargs: object) -> None:
        command = "git"
        raise subprocess.TimeoutExpired(command, 30)

    mocker.patch.object(subprocess, "run", autospec=True, side_effect=hang)
    with pytest.raises(Invalid, match="ref lookup timed out after 30 seconds"):
        coordinator.listing("example-org/example-repo", "refs/pull/2/head")


def test_a_lookup_reports_a_missing_git(lookup_git: Path) -> None:
    lookup_git.unlink()
    with pytest.raises(FileNotFoundError):
        coordinator.listing("example-org/example-repo", "refs/pull/2/head")
