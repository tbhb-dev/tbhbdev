"""Launch and synchronize versions with injected Git, SSH, uv and exec calls."""

import argparse
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from pwd import getpwuid
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import transport
from tbhbdev.agent.decisions import remote_host
from tbhbdev.agent.driver import version_heal
from tbhbdev.agent.driver.inputs import checked_prompt
from tbhbdev.agent.model import Invalid
from tbhbdev.install import cli_build, version_check
from tbhbdev.support import ssh
from tbhbdev.testing.builders.agent import settings
from tbhbdev.testing.builders.agent_host_example import commit, git

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

CONFIG = settings()
HOST = CONFIG.hosts[0]
HEAD = "a" * 40
OLD = "b" * 40
NEW_LINE = f"tbhbdev 0 ({HEAD})"
OLD_LINE = f"tbhbdev 0 ({OLD})"
UNSTAMPED_LINE = "tbhbdev 0 (editable /example)"
URL = "https://github.com/tbhb-dev/tbhbdev"
REF = "refs/heads/main"
GIT_OVERRIDES = ("-c", "credential.helper=", "-c", "http.extraHeader=")
GIT = [
    shutil.which("git", path=version_check.TOOL_PATH) or "git",
    *GIT_OVERRIDES,
    "ls-remote",
    URL,
    REF,
]
INSTALL = ["/bin/sh", "-c", cli_build.script(HEAD, URL)]
SUMMARY = f"{OLD} {HEAD} ok 0.1s"
LIVE = Path(getpwuid(os.getuid()).pw_dir) / ".local/bin/tbhbdev"
RETRY = "_TBHB_AGENT_VERSION_HEAL"
ORIGIN = subprocess.CompletedProcess(GIT, 0, f"{HEAD}\t{REF}\n".encode())
INSTALLED = subprocess.CompletedProcess(INSTALL, 0, SUMMARY.encode())
NETWORK_ENV = {
    "HTTPS_PROXY": "http://proxy.example:3128",
    "SSL_CERT_FILE": "/example/uv-ca.pem",
    "GIT_SSL_CAINFO": "/example/git-ca.pem",
}


@pytest.fixture(autouse=True)
def fresh_launch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(RETRY, raising=False)
    for key in NETWORK_ENV:
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize("scope", ["--local", "--global"])
def test_read_origin_ignores_git_url_rewrites(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch, scope: str
) -> None:
    env = {"PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
    git(isolated_home, "init", "--template=", "--initial-branch=main", env=env)
    fake_head = commit(isolated_home, "fake main", env=env)
    key = f"url.{isolated_home.as_uri()}.insteadOf"
    git(isolated_home, "config", scope, key, URL, env=env)
    # Disable real HTTPS while still allowing a rewrite to the test repository.
    command = ["-c", "protocol.https.allow=never", "ls-remote", URL, REF]
    assert git(isolated_home, *command, env=env) == f"{fake_head}\t{REF}"
    monkeypatch.chdir(isolated_home)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(isolated_home / ".gitconfig"))
    status, output = version_heal.read_origin([GIT[0], *command], version_check.TIMEOUT)
    assert status != 0
    assert output == ""


def test_read_origin_uses_fixed_url_and_clean_git_context(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    monkeypatch.setenv("GIT_DIR", "/example/.git")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "credential.helper")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "example")
    run = mocker.patch.object(subprocess, "run", autospec=True, return_value=ORIGIN)

    assert version_heal.read_origin(
        [GIT[0], "ls-remote", URL, REF], version_check.TIMEOUT
    ) == (0, f"{HEAD}\t{REF}\n")
    run.assert_called_once()
    assert run.call_args.args == (GIT,)
    cwd = Path(run.call_args.kwargs["cwd"])
    assert cwd.is_absolute()
    assert cwd != Path.cwd()
    home = getpwuid(os.getuid()).pw_dir
    assert run.call_args.kwargs["env"] == {
        "HOME": home,
        "PATH": f"{version_check.TOOL_PATH}:{home}/.local/bin",
        "GIT_CEILING_DIRECTORIES": str(cwd.parent),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "/bin/false",
    }


def test_heal_ignores_path_overrides_and_root_git_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    root, origin = tmp_path / "root", tmp_path / "origin"
    for repo in (root, origin):
        repo.mkdir()
        git(repo, "init", "--template=", "--initial-branch=main")
    head = commit(origin, "expected main")
    other = commit(root, "rewritten main")
    url = origin.as_uri()
    git(root, "config", "--local", f"url.{root.as_uri()}.insteadOf", url)
    assert git(root, "ls-remote", url, REF) == f"{other}\t{REF}"

    approved = tmp_path / "approved"
    approved.mkdir()
    # Probe uv without reinstalling the CLI. The Bazel test can run without uv.
    home = getpwuid(os.getuid()).pw_dir
    uv = shutil.which("uv", path=f"{version_check.TOOL_PATH}:{home}/.local/bin")
    probe = approved / "uv"
    probe.write_text(f"#!/bin/sh\nexec {shlex.quote(uv or '/bin/true')} --version\n")
    probe.chmod(0o755)
    shadow = tmp_path / "shadow"
    shadow.mkdir()
    for name in ("git", "uv"):
        binary = shadow / name
        binary.write_text("#!/bin/sh\nexit 99\n")
        binary.chmod(0o755)
    monkeypatch.setenv("PATH", str(shadow), prepend=os.pathsep)
    tool_path = f"{approved}:{version_check.TOOL_PATH}"
    mocker.patch.object(version_check, "TOOL_PATH", autospec=False, new=tool_path)
    mocker.patch.object(version_check, "REPO_URL", autospec=False, new=url)
    mocker.patch.object(version_heal, "_TEMP_ROOT", autospec=False, new=str(root))
    monkeypatch.chdir(root)
    mocker.patch.object(
        version_heal.version, "line", autospec=True, return_value=OLD_LINE
    )
    restart = mocker.patch.object(version_heal, "restart", autospec=True)
    mocker.patch.object(
        cli_build, "script", autospec=True, return_value="exec uv --version"
    )
    shell = mocker.patch.object(
        transport, "shell", autospec=True, return_value=f"tbhbdev 0 ({head})"
    )
    assert version_heal.heal_hosts(CONFIG, [HOST.name]) == 0
    restart.assert_called_once()
    assert [c.args[2] for c in shell.call_args_list] == [
        "# tbhbdev-heal-probe\n" + remote_host.installed(HOST),
        remote_host.repair(HOST),
    ]


def test_expired_candidate_heal_preserves_the_mismatch(
    mocker: MockerFixture,
) -> None:
    shell = mocker.patch.object(
        transport, "shell", autospec=True, return_value=OLD_LINE
    )
    mocker.patch.object(
        version_heal.version, "line", autospec=True, return_value=NEW_LINE
    )
    mismatch = f"version mismatch: driver {NEW_LINE!r}; host {OLD_LINE!r}"
    assert version_heal.heal_candidate(CONFIG, HOST, 30, 0) == (
        mismatch,
        "launch deadline exceeded",
    )
    shell.assert_called_once()


def test_driver_install_cannot_restart_twice(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    monkeypatch.setenv(RETRY, "original mismatch")
    mocker.patch.object(version_check, "latest", autospec=True, return_value=HEAD)
    run = mocker.patch.object(
        subprocess,
        "run",
        autospec=True,
        side_effect=AssertionError("second install attempted"),
    )
    with pytest.raises(OSError, match="driver already restarted once"):
        version_heal.sync(CONFIG, HOST, UNSTAMPED_LINE, NEW_LINE)
    run.assert_not_called()


@pytest.mark.parametrize("heal_first", [False, True])
def test_version_check_retries_a_successful_host_sync_only_once(
    mocker: MockerFixture, heal_first: bool
) -> None:
    shell = mocker.patch.object(
        transport,
        "shell",
        autospec=True,
        side_effect=[OLD_LINE, SUMMARY] if heal_first else [SUMMARY],
    )
    mocker.patch.object(
        version_heal.version, "line", autospec=True, return_value=NEW_LINE
    )
    mismatch = f"version mismatch: driver {NEW_LINE!r}; host {OLD_LINE!r}"
    if heal_first:
        assert version_heal.heal_candidate(CONFIG, HOST, 30) is None
        with pytest.raises(Invalid) as caught:
            version_heal.check(CONFIG, HOST, NEW_LINE, OLD_LINE)
        assert str(caught.value) == f"{mismatch} (after one sync)"
        assert shell.call_count == 2
    else:
        assert version_heal.check(CONFIG, HOST, NEW_LINE, OLD_LINE) == mismatch
        shell.assert_called_once()


def test_versions_match_without_sync(mocker: MockerFixture) -> None:
    error = AssertionError("unexpected sync")
    run = mocker.patch.object(subprocess, "run", autospec=True, side_effect=error)
    shell = mocker.patch.object(transport, "shell", autospec=True, side_effect=error)
    assert version_heal.check(CONFIG, HOST, OLD_LINE, OLD_LINE) is None
    run.assert_not_called()
    shell.assert_not_called()


def test_sync_targets_driver_when_main_is_ahead(
    mocker: MockerFixture,
) -> None:
    run = mocker.patch.object(
        subprocess, "run", autospec=True, side_effect=[ORIGIN, INSTALLED]
    )
    restart = mocker.patch.object(version_heal, "restart", autospec=True)
    shell = mocker.patch.object(
        version_heal.transport,
        "shell",
        autospec=True,
        return_value=f"{HEAD} {OLD} ok 0.1s",
    )

    version_heal.sync(CONFIG, HOST, OLD_LINE, NEW_LINE)

    shell.assert_called_once()
    assert cli_build.script(OLD, URL) in shell.call_args.args[2]
    run.assert_not_called()
    restart.assert_not_called()


@pytest.mark.parametrize("after", [NEW_LINE, OLD_LINE])
def test_heal_checks_main_when_driver_and_host_match(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    after: str,
) -> None:
    mocker.patch.object(
        version_heal.version, "line", autospec=True, return_value=OLD_LINE
    )
    mocker.patch.object(
        subprocess, "run", autospec=True, side_effect=[ORIGIN, INSTALLED]
    )
    mocker.patch.object(version_heal, "restart", autospec=True)
    shell = mocker.patch.object(
        version_heal.transport,
        "shell",
        autospec=True,
        side_effect=[OLD_LINE, SUMMARY, after, ""],
    )
    status = version_heal.heal_hosts(CONFIG, [HOST.name])
    assert status == (0 if after == NEW_LINE else 1)
    assert HEAD in shell.call_args_list[1].args[2]
    if after == NEW_LINE:
        assert shell.call_args_list[3].args[2] == remote_host.repair(HOST)
    else:
        assert len(shell.call_args_list) == 3
    assert capsys.readouterr().out.splitlines() == [
        f"{HOST.name}: before {OLD_LINE}",
        *([f"{HOST.name}: after {after}"] if after == NEW_LINE else []),
        *(
            []
            if after == NEW_LINE
            else [f"{HOST.name}: heal failed: expected {HEAD}, got {after}"]
        ),
    ]


def test_heal_runs_host_repair_and_reports_repair_failure(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mocker.patch.object(
        version_heal.version, "line", autospec=True, return_value=NEW_LINE
    )
    mocker.patch.object(subprocess, "run", autospec=True, return_value=ORIGIN)
    shell = mocker.patch.object(
        version_heal.transport,
        "shell",
        autospec=True,
        side_effect=[NEW_LINE, ssh.TransportError("repair failed")],
    )
    assert version_heal.heal_hosts(CONFIG, [HOST.name]) == 1
    assert [c.args[2] for c in shell.call_args_list] == [
        "# tbhbdev-heal-probe\n" + remote_host.installed(HOST),
        remote_host.repair(HOST),
    ]
    assert capsys.readouterr().out.splitlines() == [
        f"{HOST.name}: before {NEW_LINE}",
        f"{HOST.name}: heal failed: repair failed",
    ]


def test_heal_prints_the_original_version_before_a_driver_restart(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mocker.patch.object(
        version_heal.version, "line", autospec=True, return_value=OLD_LINE
    )
    mocker.patch.object(
        subprocess, "run", autospec=True, side_effect=[ORIGIN, INSTALLED]
    )
    mocker.patch.object(
        version_heal, "restart", autospec=True, side_effect=SystemExit(0)
    )
    mocker.patch.object(
        version_heal.transport, "shell", autospec=True, side_effect=[OLD_LINE, SUMMARY]
    )
    with pytest.raises(SystemExit):
        version_heal.heal_hosts(CONFIG, [HOST.name])
    assert capsys.readouterr().out == f"{HOST.name}: before {OLD_LINE}\n"


@pytest.mark.parametrize("installed", [NEW_LINE, "tbhbdev 0 (unknown)"])
def test_driver_sync_execs_the_same_argv_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    installed: str,
) -> None:
    argv = ["/example/bin/tbhbdev", "agent", "exec", "sample", "brief.md"]
    original = f"version mismatch: driver {UNSTAMPED_LINE!r}; host {installed!r}"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(tmp_path))
    for key, value in NETWORK_ENV.items():
        monkeypatch.setenv(key, value)

    def execv(path: Path, args: list[str]) -> None:
        assert path == LIVE
        assert args == [str(LIVE), *argv[1:]]
        assert os.environ[RETRY] == original
        with pytest.raises(Invalid) as caught:
            version_heal.check(CONFIG, HOST, NEW_LINE, OLD_LINE)
        assert str(caught.value) == f"{original} (after one sync)"
        raise SystemExit(1)

    mocker.patch.object(sys, "argv", autospec=False, new=argv)
    restart = mocker.patch.object(
        version_heal.os, "execv", autospec=True, side_effect=execv
    )
    run = mocker.patch.object(
        subprocess, "run", autospec=True, side_effect=[ORIGIN, INSTALLED]
    )
    shell = mocker.patch.object(transport, "shell", autospec=True, return_value=SUMMARY)
    with pytest.raises(SystemExit):
        version_heal.check(CONFIG, HOST, UNSTAMPED_LINE, installed)
    restart.assert_called_once()
    assert [call.args[0] for call in run.call_args_list] == [GIT, INSTALL]
    origin_call, install_call = [call.kwargs for call in run.call_args_list]
    assert Path(install_call["cwd"]) != tmp_path
    assert install_call["env"] == origin_call["env"]
    assert "UV_TOOL_BIN_DIR" not in install_call["env"]
    assert {key: install_call["env"][key] for key in NETWORK_ENV} == NETWORK_ENV
    for call in (origin_call, install_call):
        assert call["check"] is False
        assert call["input"] == b""
        assert call["stderr"] == subprocess.DEVNULL
    assert RETRY not in os.environ
    log = capsys.readouterr().err.splitlines()
    assert log[-1] == f"version heal: {SUMMARY}"
    if installed == NEW_LINE:
        assert len(log) == 1
        shell.assert_not_called()
    else:
        assert log[0] == f"version heal: {SUMMARY}"
        shell.assert_called_once()


def test_matching_retry_consumes_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(RETRY, "original mismatch")
    assert version_heal.check(CONFIG, HOST, NEW_LINE, NEW_LINE) is None
    assert RETRY not in os.environ


def test_empty_brief_is_refused_after_driver_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompt = tmp_path / "brief.md"
    prompt.touch()
    args = argparse.Namespace(
        name="sample",
        prompt_file=prompt,
        fetch_ref=[],
        profile="build",
        start_ref=None,
        ref=None,
    )
    assert checked_prompt(args) == ""
    monkeypatch.setenv(RETRY, "original mismatch")
    with pytest.raises(Invalid, match="brief is empty after the driver restarted"):
        checked_prompt(args)


def test_module_restart_uses_switched_entry_point(
    mocker: MockerFixture,
) -> None:
    args = ["agent", "exec"]
    mocker.patch.object(
        sys, "argv", autospec=False, new=["/example/tbhbdev/__main__.py", *args]
    )
    restart = mocker.patch.object(
        version_heal.os,
        "execv",
        autospec=True,
        side_effect=FileNotFoundError("Python missing"),
    )
    with pytest.raises(FileNotFoundError, match="Python missing"):
        version_heal.restart("original mismatch")
    restart.assert_called_once_with(LIVE, [str(LIVE), *args])
    assert RETRY not in os.environ


@pytest.mark.parametrize(
    ("local", "installed", "failure"),
    [
        (UNSTAMPED_LINE, NEW_LINE, PermissionError("cannot start installer")),
        (NEW_LINE, OLD_LINE, ssh.TransportError("SSH failed")),
    ],
)
def test_sync_failure_preserves_the_mismatch(
    mocker: MockerFixture,
    local: str,
    installed: str,
    failure: OSError,
) -> None:
    mocker.patch.object(subprocess, "run", autospec=True, side_effect=[ORIGIN, failure])
    mocker.patch.object(transport, "shell", autospec=True, side_effect=failure)
    with pytest.raises(Invalid) as caught:
        version_heal.check(CONFIG, HOST, local, installed)
    assert str(caught.value) == (
        f"version mismatch: driver {local!r}; host {installed!r}"
        f" (version sync failed: {failure})"
    )


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (FileNotFoundError(), "local install shell could not start"),
        (subprocess.TimeoutExpired(INSTALL, 1), "local install timed out"),
        (subprocess.CompletedProcess(INSTALL, 1, b"build failed"), "build failed"),
    ],
)
def test_local_install_failure_does_not_restart(
    mocker: MockerFixture,
    failure: object,
    message: str,
) -> None:
    mocker.patch.object(subprocess, "run", autospec=True, side_effect=[ORIGIN, failure])
    restart = mocker.patch.object(version_heal, "restart", autospec=True)

    with pytest.raises(Invalid, match=message):
        version_heal.check(CONFIG, HOST, UNSTAMPED_LINE, NEW_LINE)
    restart.assert_not_called()


@pytest.mark.parametrize(
    "origin",
    [
        OSError("Git missing"),
        FileNotFoundError(),
        subprocess.TimeoutExpired(GIT, 1, output=b"partial"),
        subprocess.CompletedProcess(GIT, 1, b""),
        subprocess.CompletedProcess(GIT, 0, b"garbled"),
    ],
)
def test_no_install_preserves_the_mismatch(
    mocker: MockerFixture, origin: object
) -> None:
    run = mocker.patch.object(subprocess, "run", autospec=True, side_effect=[origin])
    shell = mocker.patch.object(transport, "shell", autospec=True)
    with pytest.raises(Invalid) as caught:
        version_heal.check(CONFIG, HOST, UNSTAMPED_LINE, OLD_LINE)
    assert (
        str(caught.value)
        == f"version mismatch: driver {UNSTAMPED_LINE!r}; host {OLD_LINE!r}"
    )
    run.assert_called_once()
    shell.assert_not_called()


def test_failed_remote_build_reports_summary(mocker: MockerFixture) -> None:
    summary = f"{OLD} {OLD} failed 0.1s"
    mocker.patch.object(subprocess, "run", autospec=True, return_value=ORIGIN)
    mocker.patch.object(
        transport, "shell", autospec=True, return_value=f"{summary}\ninstall failed\n"
    )

    with pytest.raises(Invalid, match=summary):
        version_heal.check(CONFIG, HOST, NEW_LINE, OLD_LINE)
