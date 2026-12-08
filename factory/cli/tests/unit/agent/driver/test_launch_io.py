"""Exercise coordinator launch through fake tools and run records."""

import base64
import contextlib
import io
import json
import shlex
import subprocess
import tarfile
import time
from importlib.metadata import PathDistribution
from typing import TYPE_CHECKING

import pytest
from agent_cli_example import run_agent
from agent_driver_example import (
    Remote,
    setup,
)
from agent_example import MARKER
from driver_scenarios import (
    COMMIT,
    CONFIG,
    arguments,
    command,
    launch,
)
from opentelemetry.sdk.trace import TracerProvider

from tbhbdev import secrets, userconfig, version
from tbhbdev.agent import cli_bundle, model, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.decisions import remote_host, remote_run, remote_shell, request
from tbhbdev.agent.decisions.cli_bundle import pack
from tbhbdev.agent.driver import launch as coordinator
from tbhbdev.agent.driver import (
    metadata,
    version_heal,
)
from tbhbdev.agent.launch import usage
from tbhbdev.agent.model import Invalid
from tbhbdev.support import ssh

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from pytest_mock import MockerFixture

    from tbhbdev.agent.driver.decisions.metadata import Run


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


@pytest.mark.parametrize("build", ["commit", "editable", "missing-package"])
def test_launch_stream_and_metadata(
    remote: Remote,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    build: str,
) -> None:
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    build_commit, digest = fake_installation(remote, mocker, build)
    schema = remote.root / "schema.json"
    schema.write_text('{"type":"object"}')
    assert (
        launch(
            remote,
            "--schema",
            str(schema),
            "--class",
            "test",
            "--variant",
            "one",
            "--role",
            "worker",
            "--no-expect-commit",
            "--fetch-ref",
            "refs/pull/391/head",
            "--fetch-ref",
            "refs/heads/fix-392",
        )
        == 0
    )
    assert capsys.readouterr() == (
        "sample: launched host=example-linux account=agent\n",
        "",
    )
    data = json.loads((remote.state / "sample.request.json").read_text())
    parsed = request.parse(data)
    assert request.to_dict(parsed) == data
    assert (parsed.class_, parsed.variant, parsed.role) == ("test", "one", "worker")
    assert parsed.commit is None
    assert parsed.account == "agent"
    assert parsed.timeout is None
    assert parsed.startup_deadline_seconds == 120
    assert parsed.fetch_refs == ("refs/pull/391/head", "refs/heads/fix-392")
    assert parsed.no_commit
    assert (remote.state / "sample.prompt").read_text() == remote.prompt.read_text()
    assert (remote.state / "sample.schema.json").read_text() == schema.read_text()
    assert remote.state.stat().st_mode & 0o777 == 0o700
    for suffix in (".request.json", ".prompt", ".schema.json"):
        assert (remote.state / ("sample" + suffix)).stat().st_mode & 0o777 == 0o600
    meta = remote.local / "tbhbdev/agent-runs/sample.json"
    record = json.loads(meta.read_text())
    assert record == {
        **data,
        "host": "example-linux",
        "started": record["started"],
        "owner": record["owner"],
        "launcher": "tools",
        "launcher_session": "session-1",
        "cleaning": False,
        "ignore_limits": False,
        "cli_commit": build_commit,
        "cli_sha256": digest,
        "admission": {
            "load": 0.5,
            "cpus": 4,
            "memory_available_kib": 6_291_456,
            "pressure": None,
            "recent_admitted": 0,
            "held_slots": 0,
        },
    }
    assert len(record["owner"]) == 32
    assert (remote.state / "sample.owner").read_text() == record["owner"] + "\n"
    assert record["started"].endswith("+00:00")
    assert meta.stat().st_mode & 0o777 == 0o600
    assert meta.parent.stat().st_mode & 0o777 == 0o700
    calls = remote.records("ssh")
    assert len(calls) == 4
    owner_line, archive = base64.b64decode(str(calls[1]["stdin"])).split(b"\n", 1)
    assert owner_line.decode() == record["owner"]
    with tarfile.open(fileobj=io.BytesIO(archive)) as stream:
        assert stream.getnames() == [
            "sample.request.json",
            "sample.prompt",
            "sample.schema.json",
        ]
    for tool in ("ssh", "tmux"):
        assert MARKER not in json.dumps(remote.records(tool))
    for tool in ("ssh", "tmux"):
        argv = [record["args"] for record in remote.records(tool)]
        assert record["owner"] not in json.dumps(argv)
    assert MARKER not in meta.read_text()
    tmux = remote.records("tmux")[0]["args"]
    assert tmux == shlex.split(
        f"-S {remote.root}/sockets/agents -f /dev/null has-session -t =ag-sample"
    )


def test_an_unexpected_pack_error_is_not_suppressed(
    remote: Remote, mocker: MockerFixture
) -> None:
    def broken() -> tuple[bytes, str, str]:
        message = "unexpected"
        raise RuntimeError(message)

    mocker.patch.object(cli_bundle, "installed", autospec=True, side_effect=broken)
    with pytest.raises(RuntimeError, match="unexpected"):
        launch(remote)


def test_the_pack_runs_before_the_launch_lock(
    remote: Remote, mocker: MockerFixture
) -> None:
    events: list[str] = []
    real_lock = metadata.launch_lock
    real_installed = cli_bundle.installed

    @contextlib.contextmanager
    def lock() -> Generator[None]:
        events.append("enter")
        with real_lock():
            yield

    def installed() -> tuple[bytes, str, str]:
        events.append("pack")
        return real_installed()

    mocker.patch.object(coordinator, "launch_lock", autospec=True, side_effect=lock)
    mocker.patch.object(cli_bundle, "installed", autospec=True, side_effect=installed)
    fake_installation(remote, mocker, "commit")
    assert launch(remote) == 0
    assert events == ["pack", "enter"]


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
                "--claude-profile",
                "Missing",
            ),
            "profile 'Missing' isn't defined",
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


@pytest.mark.parametrize("name", ["../bad", "-bad", "a b", "a" * 65, ""])
def test_bad_name(
    remote: Remote, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    args = arguments(remote)
    args[-2] = name
    assert run_agent(args) in (1, 2)
    assert remote.records("ssh") == []
    assert capsys.readouterr().err


def test_version_mismatch(
    remote: Remote, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
) -> None:
    mocker.patch.object(
        version_heal, "read_origin", autospec=True, return_value=(1, "")
    )
    remote.configure(version="tbhbdev example-other")
    assert launch(remote) == 1
    message = capsys.readouterr().err
    assert "version mismatch" in message
    assert version.line() in message
    assert "tbhbdev example-other" in message
    assert "heal failed:" in message
    assert remote.records("ssh") == []
    assert len(remote.records("ssh", limits=True)) == 1


def test_review_without_ref_starts_nothing(
    remote: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch(remote, "--profile", "review") == 1
    assert "a review run needs --ref" in capsys.readouterr().err
    assert remote.records("ssh") == []


def test_review_check_refuses_empty_ref(
    remote: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch(remote, "--profile", "review", "--ref", "") == 1
    assert "a review run needs --ref" in capsys.readouterr().err
    assert remote.records("ssh") == []
    assert not metadata.metadata_path("sample").exists()


def test_a_review_checks_and_saves_inside_the_launch_lock(
    remote: Remote, mocker: MockerFixture
) -> None:
    events: list[str] = []
    real_lock = metadata.launch_lock
    real_save = metadata.save

    @contextlib.contextmanager
    def lock() -> Generator[None]:
        events.append("enter")
        with real_lock():
            yield
        events.append("exit")

    def refuse(*_args: object) -> None:
        events.append("check")

    def save(run: Run) -> None:
        events.append("save")
        real_save(run)

    mocker.patch.object(coordinator, "launch_lock", autospec=True, side_effect=lock)
    mocker.patch.object(
        coordinator, "refuse_live_duplicate", autospec=True, side_effect=refuse
    )
    mocker.patch.object(coordinator, "save", autospec=True, side_effect=save)
    assert launch(remote, "--profile", "review", "--ref", COMMIT) == 0
    assert events == ["enter", "check", "save", "exit"]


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


@pytest.mark.parametrize("ref", ["topic", "refs/pull/2/head", COMMIT])
def test_review_ref(remote: Remote, ref: str) -> None:
    remote.configure(refs=f"{COMMIT}\t{ref}\n")
    assert launch(remote, "--profile", "review", "--ref", ref) == 0
    assert (
        json.loads((remote.state / "sample.request.json").read_text())["commit"]
        == COMMIT
    )
    calls = remote.records("ssh")
    assert "--version" in str(calls[0]["args"])
    git = remote.records("git")
    if ref == COMMIT:
        assert git == []
    else:
        assert git == [
            {
                "args": [
                    *shlex.split(remote_shell.GIT_FLAGS)[1:],
                    "-c",
                    "credential.helper=!gh auth git-credential",
                    "ls-remote",
                    "--exit-code",
                    "--",
                    "https://github.com/example-org/example-repo.git",
                    ref,
                    ref + "^{}",
                ],
                "stdin": "",
            }
        ]


@pytest.mark.parametrize("profile", [None, "Primary", "PRIMARY"])
def test_claude_case(
    remote: Remote, profile: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    options = () if profile is None else ("--claude-profile", profile)
    assert (
        launch(remote, "--harness", "claude", "--reason", "example-gap", *options) == 0
    )
    assert (
        json.loads((remote.state / "sample.request.json").read_text())["claude_profile"]
        == "primary"
    )
    assert command("send", "hello") == 1
    assert "Claude delivery is not built" in capsys.readouterr().err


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


def test_stream_transport_failure_never_kills(
    remote: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    remote.configure(ssh=[None, {"rc": 255}], kill_rc="1\n")
    assert launch(remote) == 1
    assert "not owner" in capsys.readouterr().err
    assert not metadata.metadata_path("sample").exists()
    assert not (remote.state / "sample.exit_code").exists()


def test_exec_spends_one_startup_budget(remote: Remote, mocker: MockerFixture) -> None:
    steps: list[str] = []

    def shell(
        settings: model.Settings,
        host: model.Host,
        script: str,
        _stdin: transport.Stdin | None = None,
        *,
        timeout: float,
    ) -> str:
        assert settings == CONFIG
        assert host == CONFIG.hosts[0]
        if "# tbhbdev-heal-probe" in script:
            assert timeout == 110
            steps.append("version")
            return version.line() + "\n"
        if script == remote_host.limits(CONFIG.hosts[0]):
            assert timeout == 110
            steps.append("limits")
            return "0.5 4 12582912 6291456 100 0 - -"
        if script == remote_host.check_slot(CONFIG.hosts[0], model.Profile.BUILD):
            steps.append("slot")
            return ""
        assert script == remote_host.installed(CONFIG.hosts[0])
        assert timeout == 90
        steps.append("preflight")
        return version.line() + "\n"

    def stream(
        settings: model.Settings,
        host: model.Host,
        name: str,
        *,
        inputs: transport.Inputs,
        timeout: float,
    ) -> None:
        assert settings == CONFIG
        assert host == CONFIG.hosts[0]
        assert name == "sample"
        assert timeout == 80
        assert inputs.owner == metadata.load(CONFIG, "sample").owner
        assert inputs.schema is None
        assert inputs.prompt.endswith("Carry out the example.\n")
        assert json.loads(inputs.request)["commit"] is None
        steps.append("stream")

    def call(
        settings: model.Settings,
        host: model.Host,
        argv: tuple[str, ...],
        stdin: transport.Stdin | None,
        *,
        timeout: float,
    ) -> str:
        assert settings == CONFIG
        assert host == CONFIG.hosts[0]
        assert stdin == transport.Stdin(metadata.load(CONFIG, "sample").owner)
        assert argv == remote_run.start("sample", CONFIG.sockets_dir, CONFIG.hosts[0])
        assert timeout == 70
        steps.append("start")
        return ""

    def read(
        settings: model.Settings,
        host: model.Host,
        name: tuple[str, str],
        *,
        timeout: float,
    ) -> transport.Reading:
        assert settings == CONFIG
        assert host == CONFIG.hosts[0]
        assert name == ("sample", metadata.load(CONFIG, "sample").owner)
        assert timeout == 60
        steps.append("poll")
        return transport.Reading("running", None, launched=True, session=True, text="")

    mocker.patch.object(transport, "shell", autospec=True, side_effect=shell)
    mocker.patch.object(transport, "stream", autospec=True, side_effect=stream)
    mocker.patch.object(transport, "call", autospec=True, side_effect=call)
    mocker.patch.object(transport, "read", autospec=True, side_effect=read)
    assert launch(remote) == 0
    assert steps == [
        "version", "limits", "slot", "preflight", "stream", "start", "poll",
    ]  # fmt: skip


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


def test_review_version_mismatch_precedes_clone_read(
    remote: Remote, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
) -> None:
    mocker.patch.object(
        version_heal, "read_origin", autospec=True, return_value=(1, "")
    )
    remote.configure(version="tbhbdev example-other")
    assert launch(remote, "--profile", "review", "--ref", "topic") == 1
    message = capsys.readouterr().err
    assert version.line() in message
    assert "tbhbdev example-other" in message
    assert remote.records("git") == []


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
    original = transport.stream

    def fail(
        config: model.Settings,
        host: model.Host,
        name: str,
        *,
        inputs: transport.Inputs,
        timeout: float,
    ) -> None:
        if transferred:
            original(config, host, name, inputs=inputs, timeout=timeout)
        else:
            remote.configure(ssh=[{"rc": 255}])
        message = "lost transfer reply"
        raise ssh.TransportError(message)

    mocker.patch.object(transport, "stream", autospec=True, side_effect=fail)
    assert launch(remote) == 75
    assert metadata.metadata_path("sample").exists()
    assert capsys.readouterr() == (
        "sample: launch unconfirmed host=example-linux phase=unreachable\n",
        "",
    )
    assert not any("kill-session" in str(r) for r in remote.records("tmux"))


def test_lost_start_reply_keeps_unreachable_run_reachable(
    remote: Remote,
    monkeypatch: pytest.MonkeyPatch,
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

    with monkeypatch.context() as patch:
        patch.setattr(transport, "call", lost_reply)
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


def test_start_command_names_the_launch_trace_to_the_run_host() -> None:
    argv = remote_run.start("sample", CONFIG.sockets_dir, CONFIG.hosts[0])
    traceparent = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    started = coordinator.start_command(argv, traceparent)
    assert started[:-1] == argv[:-1]
    assert started[-1] == f"{argv[-1]} --traceparent {traceparent}"
    assert coordinator.start_command(argv, None) == argv


def test_launch_traceparent_is_the_current_span(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OTEL_SDK_DISABLED", "false")
    assert coordinator.launch_traceparent() is None
    tracer = TracerProvider().get_tracer("test")
    with tracer.start_as_current_span("launch") as span:
        context = span.get_span_context()
        assert coordinator.launch_traceparent() == (
            f"00-{context.trace_id:032x}-{context.span_id:016x}-"
            f"{int(context.trace_flags):02x}"
        )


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
