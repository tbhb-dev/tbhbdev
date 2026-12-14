# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the host fitness checks, with every input faked."""

# gazelle:include_dep //factory/cli/src/tbhbdev:command_modules

import json
import os
import socket
import subprocess
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from tbhbdev import command as cli_command
from tbhbdev import userconfig
from tbhbdev.agent.model import OS, Host
from tbhbdev.host import command as hc
from tbhbdev.support import host_tools, ssh
from tbhbdev.testing.fixtures.fake_tool import write_fake

if TYPE_CHECKING:
    from pathlib import Path

BASE = "2026-01-01T00:00:00Z"
LATE = "2026-01-01T07:00:00Z"
PROBE = "{} 4 64000000 60000000 0 0 - -\n2 1\n"


def git(repo: Path, *args: str, when: str = BASE) -> None:
    env = {**os.environ, "GIT_COMMITTER_DATE": when, "GIT_AUTHOR_DATE": when}
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True, env=env)


@pytest.fixture
def repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """An origin with one commit and a clone of it, with no user Git config."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    origin, clone = tmp_path / "origin", tmp_path / "clone"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    (origin / "mise.toml").write_text('[tools]\nruff = "1.2.0"\n')
    git(origin, "add", ".")
    git(origin, "commit", "-q", "-m", "x")
    git(tmp_path, "clone", "-q", str(origin), str(clone))
    return origin, clone


@pytest.mark.parametrize(
    ("extra", "when", "ok"), [(3, BASE, True), (60, BASE, False), (1, LATE, False)]
)
def test_clone_lag(repos: tuple[Path, Path], extra: int, when: str, ok: bool) -> None:
    origin, clone = repos
    for _ in range(extra):
        git(origin, "commit", "-q", "--allow-empty", "-m", "x", when=when)
    assert hc.clone_check(clone, fetch=False).value.startswith("0 commits")
    result = hc.clone_check(clone, fetch=True)
    assert (result.ok, result.repair) == (ok, "none" if ok else "fetch-clone")
    assert result.value.startswith(f"{extra} commits")


@pytest.mark.usefixtures("repos")
def test_clone_unusable(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", str(tmp_path / "bare"))
    for path in (tmp_path / "none", tmp_path / "bare"):
        result = hc.clone_check(path, fetch=True)
        assert (result.ok, result.repair) == (False, "fetch-clone")


def install_pin(home: Path, version: str) -> None:
    executable = home / ".local/share/mise/installs/ruff" / version / "ruff"
    executable.parent.mkdir(parents=True)
    write_fake(executable, "", version=version)


@pytest.fixture
def mise_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("MISE_DATA_DIR", raising=False)
    return tmp_path / "home"


@pytest.mark.parametrize("on_path", ["1.1.0", "1.2.0", None])
def test_tools_follow_the_pinned_install_not_the_path(
    repos: tuple[Path, Path], mise_home: Path, tmp_path: Path, on_path: str | None
) -> None:
    clone = repos[1]
    (clone / "mise.toml").write_text('[tools]\nruff = "9.9.9"\n')  # only origin counts
    install_pin(mise_home, "1.2.0")
    if on_path:
        (mise_home / ".local/bin").mkdir(parents=True)
        write_fake(mise_home / ".local/bin/ruff", "", version=on_path)
    result = hc.tools_check(clone, mise_home)
    assert (result.ok, result.repair) == (True, "none")
    assert not hc.tools_check(tmp_path / "none", mise_home).ok


@pytest.mark.parametrize("on_path", [None, "1.2.0"])
def test_tools_not_installed_need_the_install_repair(
    repos: tuple[Path, Path], mise_home: Path, on_path: str | None
) -> None:
    (mise_home / ".local/bin").mkdir(parents=True)
    if on_path:
        write_fake(mise_home / ".local/bin/ruff", "", version=on_path)
    result = hc.tools_check(repos[1], mise_home)
    assert (result.ok, result.repair) == (False, "install-tools")
    assert "ruff missing, expected pinned version 1.2.0" in result.value


def test_tools_installed_at_another_version_need_the_install_repair(
    repos: tuple[Path, Path], mise_home: Path
) -> None:
    install_pin(mise_home, "1.2.0")
    write_fake(
        mise_home / ".local/share/mise/installs/ruff/1.2.0/ruff", "", version="1.3.0"
    )
    result = hc.tools_check(repos[1], mise_home)
    assert (result.ok, result.repair) == (False, "install-tools")
    assert "ruff reports 1.3.0" in result.value


@pytest.mark.parametrize(
    ("readings", "failing"),
    [
        ((50, 50, 79), None),
        ((14, 50, 0), ("disk", "clean-disk")),
        ((50, 14, 0), ("disk", "clean-disk")),
        ((50, 50, 85), ("tmp-inodes", "clean-tmp")),
    ],
)
def test_disk_and_inodes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    readings: tuple[int, int, int],
    failing: tuple[str, str] | None,
) -> None:
    (tmp_path / ".cache/bazel").mkdir(parents=True)
    free, bazel, used = readings

    def statvfs(path: object) -> SimpleNamespace:
        left = bazel if str(path).endswith(".cache/bazel") else free
        return SimpleNamespace(
            f_blocks=100, f_bavail=left, f_files=100, f_ffree=100 - used
        )

    monkeypatch.setattr(os, "statvfs", statvfs)
    found = [hc.disk_check(tmp_path), hc.inode_check()]
    bad = [(c.name, c.repair) for c in found if not c.ok]
    assert bad == ([failing] if failing else [])


def probe(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    run = Mock(return_value=SimpleNamespace(stdout=text))
    monkeypatch.setattr(hc.tool_pins, "tool_command", run)


def test_pressure_holds_the_host_and_admitted_runs_do_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(hc.settings, "load", Mock(side_effect=userconfig.ConfigError))
    probe(monkeypatch, PROBE.format(99))
    pressure, admitted = hc.load_checks()
    assert (pressure.ok, pressure.repair) == (False, "wait-for-pressure")
    assert pressure.detail
    assert pressure.detail["held"] is True
    assert pressure.detail["load_per_core"] == 24.75
    assert (admitted.ok, admitted.value) == (True, "2")
    here = socket.gethostname().partition(".")[0]
    host = Host(here, OS.LINUX, "sh", "a", ("a",))
    other = replace(host, name="other", load_limit=1000)
    loaded = SimpleNamespace(hosts=(other, host), run_memory_mib=1)  # one is ours
    monkeypatch.setattr(hc.settings, "load", lambda: loaded)
    probe(monkeypatch, PROBE.format(1) + "unfit\n")
    assert hc.load_checks()[0].ok


@pytest.mark.parametrize(
    ("swap_used", "pressure", "held"),
    [(100, "0", False), (0, "10", True)],
)
def test_host_check_agrees_with_admission_on_pressure_and_swap(
    monkeypatch: pytest.MonkeyPatch, swap_used: int, pressure: str, held: bool
) -> None:
    monkeypatch.setattr(hc.settings, "load", Mock(side_effect=userconfig.ConfigError))
    probe(monkeypatch, f"1 4 64000000 60000000 100 {swap_used} {pressure} -\n2 1\n")
    check = hc.load_checks()[0]
    assert check.ok is not held
    assert check.detail
    assert check.detail["held"] is held


def test_an_unreadable_probe_does_not_hold_the_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(hc.settings, "load", Mock(side_effect=userconfig.ConfigError))
    probe(monkeypatch, "garbage\n")
    check = hc.load_checks()[0]
    assert check.ok
    assert check.detail == {"unreadable": "unparsable output"}


def test_account_and_tool_drift_are_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = Host("box", OS.LINUX, "zsh", "a", ("a", "b"))
    monkeypatch.setattr(hc, "_host", lambda: (host, 0))
    entries = {
        "a": SimpleNamespace(pw_shell="/bin/zsh"),
        "b": SimpleNamespace(pw_shell="/bin/sh"),
    }
    monkeypatch.setattr(hc.pwd, "getpwnam", entries.__getitem__)
    accounts = hc.accounts_check()
    assert (accounts.ok, accounts.value, accounts.repair) == (
        False,
        "b: sh, expected zsh",
        "fix-accounts",
    )
    monkeypatch.setattr(host_tools, "account_path", Mock(return_value=(str(tmp_path),)))
    for name in hc.setup.EXPECTED_TOOLS[1:]:
        write_fake(tmp_path / name, "")
    tools = hc.expected_tools_check(tmp_path)
    assert (tools.ok, tools.value) == (False, f"missing {hc.setup.EXPECTED_TOOLS[0]}")
    write_fake(tmp_path / hc.setup.EXPECTED_TOOLS[0], "")
    assert hc.expected_tools_check(tmp_path).ok


def test_expected_tools_check_requires_provisioned_gitleaks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_bin = tmp_path / ".local/bin"
    account_bin.mkdir(parents=True)
    monkeypatch.setattr(
        host_tools, "account_path", Mock(return_value=(str(account_bin),))
    )
    for name in ("git", "gh", "jq", "ssh"):
        write_fake(account_bin / name, "")
    missing = hc.expected_tools_check(tmp_path)
    assert (missing.ok, missing.value, missing.repair) == (
        False,
        "missing gitleaks",
        "install-tools",
    )

    installed = tmp_path / ".local/share/tbhbdev/gitleaks/8.30.1/gitleaks"
    installed.parent.mkdir(parents=True)
    write_fake(installed, "")
    (account_bin / "gitleaks").symlink_to(installed)
    present = hc.expected_tools_check(tmp_path)
    assert (present.ok, present.value) == (True, "all present")


def test_expected_tools_check_accepts_mise_installed_gitleaks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_bin = tmp_path / ".local/bin"
    account_bin.mkdir(parents=True)
    monkeypatch.delenv("MISE_DATA_DIR", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setattr(
        host_tools, "account_path", Mock(return_value=(str(account_bin),))
    )
    for name in ("git", "gh", "jq", "ssh"):
        write_fake(account_bin / name, "")
    mise_gitleaks = tmp_path / ".local/share/mise/installs/gitleaks/8.30.1/gitleaks"
    mise_gitleaks.parent.mkdir(parents=True)
    write_fake(mise_gitleaks, "")
    present = hc.expected_tools_check(tmp_path)
    assert (present.ok, present.value) == (True, "all present")


def test_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hc.version, "line", lambda: "tbhbdev 0.1.0 (abc123)")
    assert hc.cli_check().value == "abc123"
    monkeypatch.setattr(hc.version, "line", Mock(side_effect=ValueError))
    result = hc.cli_check()
    assert (result.ok, result.repair) == (False, "reinstall-cli")
    monkeypatch.setattr(hc.version, "line", lambda: "tbhbdev 0.1.0 (abc123)")
    monkeypatch.setitem(cli_command.COMMAND_MODULES, "gone", ("tbhbdev.gone", "x"))
    assert "tbhbdev.gone" in hc.cli_check().value


@pytest.mark.parametrize(
    ("missing", "credential"),
    [
        ("codex", "present"),
        (None, "unconfigured"),
        (None, "absent"),
        (None, "unreadable"),
        (None, "present"),
    ],
)
def test_check_launch_requirements(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    missing: str | None,
    credential: str,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(host_tools, "account_path", Mock(return_value=(str(tmp_path),)))
    for name in ("codex", "claude", "agy"):
        if name != missing:
            write_fake(tmp_path / name, "")
    ready = hc.Check("disk", ok=True, value="ok", limit="-")
    monkeypatch.setattr(hc, "run_all", Mock(return_value=[ready]))
    monkeypatch.setattr(hc.getpass, "getuser", lambda: "a")
    references = SimpleNamespace(
        account="other" if credential == "unconfigured" else "a",
        gh=None if credential == "absent" else "vault/item/field",
        pull_requests_app_client_id=None,
        pull_requests_app_pem=None,
        reviews_app_client_id=None,
        reviews_app_pem=None,
    )
    monkeypatch.setattr(
        hc.settings, "load", lambda: SimpleNamespace(credentials=(references,))
    )
    marker = os.urandom(16).hex()

    def read(_reference: str, **_kwargs: object) -> str:
        if credential == "unreadable":
            raise OSError(marker)
        return marker

    monkeypatch.setattr(hc.credentials.secrets, "read", read)
    fit = missing is None and credential == "present"
    code = hc.main(["check", "--json", "--no-fetch"], "p")
    output = capsys.readouterr()
    state = (tmp_path / ".local/state/tbhbdev/host-fitness.json").read_text()
    if any(marker in value for value in (output.out, output.err, state)):
        pytest.fail("host fitness exposed the credential", pytrace=False)
    assert code == int(not fit)
    report = json.loads(output.out)
    assert report == json.loads(state)
    assert report["fit"] is fit
    checks = {row["name"]: row for row in report["checks"]}
    for name in ("codex", "claude", "agy"):
        found = checks[f"harness-{name}"]
        assert (found["ok"], found["repair"]) == (
            name != missing,
            "install-harness" if name == missing else "none",
        )
    found = checks["push-credential"]
    assert (found["ok"], found["repair"]) == (
        credential == "present",
        "none" if credential == "present" else "configure-push-credential",
    )


@pytest.mark.parametrize(("fit", "code"), [(True, 0), (False, 1)])
def test_exit_codes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fit: bool,
    code: int,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(host_tools, "resolve", Mock(return_value="/bin/harness"))
    references = SimpleNamespace(account=hc.getpass.getuser())
    monkeypatch.setattr(
        hc.settings, "load", lambda: SimpleNamespace(credentials=(references,))
    )
    monkeypatch.setattr(hc.credentials, "push_token", Mock(return_value="opaque"))
    found = [
        hc.Check("c0", ok=True, value="v", limit="l"),
        hc.Check("c1", ok=fit, value="v", limit="l", repair="clean-tmp"),
    ]
    run = Mock(return_value=found)
    monkeypatch.setattr(hc, "run_all", run)
    flags = ["--json"] if fit else []
    assert hc.main(["check", "--no-fetch", *flags], "p") == code
    assert run.call_args.kwargs == {"fetch": False}
    state = tmp_path / ".local/state/tbhbdev/host-fitness.json"
    written = json.loads(state.read_text())
    assert written["fit"] is fit
    assert [c["name"] for c in written["checks"][:2]] == ["c0", "c1"]
    assert {"checked_at", "revision", "seconds"} <= written.keys()
    out = capsys.readouterr().out
    assert (json.loads(out) == written) if fit else "c1" in out


def test_exit_two_when_a_check_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(hc, "run_all", Mock(side_effect=OSError("boom")))
    assert hc.main(["check"], "p") == 2
    assert not (tmp_path / ".local").exists()
    with pytest.raises(SystemExit):
        hc.main(["nope"], "p")


def test_run_all_runs_every_check(monkeypatch: pytest.MonkeyPatch) -> None:
    names = [
        "cli_check",
        "clone_check",
        "tools_check",
        "disk_check",
        "inode_check",
        "accounts_check",
        "expected_tools_check",
    ]
    for name in names:
        monkeypatch.setattr(hc, name, Mock(return_value=name))
    monkeypatch.setattr(hc, "load_checks", Mock(return_value=["load"]))
    assert hc.run_all(Mock(), Mock(), fetch=False) == [*names, "load"]


PROBE_HOSTS = (
    Host("linux-box", OS.LINUX, "bash", "agent", ("agent",)),
    Host("mac-box", OS.MACOS, "zsh", "ops", ("ops",)),
)


@pytest.mark.parametrize(("host", "exit_code"), zip(PROBE_HOSTS, (0, 7), strict=True))
def test_probe_selects_host_and_forwards_result(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    host: Host,
    exit_code: int,
) -> None:
    monkeypatch.setattr(hc.settings, "load", lambda: SimpleNamespace(hosts=PROBE_HOSTS))
    probe = Mock(return_value=(exit_code, b"remote-out\n", b"remote-err\n"))
    monkeypatch.setattr(ssh, "probe", probe)

    assert hc.main(["probe", host.name, "uname -a"], "tbhbdev host") == exit_code
    probe.assert_called_once_with(
        host.name, "uname -a", account=host.account, login_shell=host.shell
    )
    assert capsys.readouterr() == ("remote-out\n", "remote-err\n")


@pytest.mark.parametrize("failure", ["config", "unknown-host", "ssh"])
@pytest.mark.usefixtures("isolated_home")
def test_probe_reports_one_error_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], failure: str
) -> None:
    host = "unknown-host" if failure == "unknown-host" else "linux-box"
    if failure == "config":
        config = userconfig.path()
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text("not = [valid toml\n")
    else:
        monkeypatch.setattr(
            hc.settings, "load", lambda: SimpleNamespace(hosts=PROBE_HOSTS)
        )
    monkeypatch.setattr(ssh, "probe", Mock(side_effect=ssh.TransportError("offline")))

    assert hc.main(["probe", host, "true"], "tbhbdev host") == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert len(err.splitlines()) == 1
    if failure != "config":
        assert ("offline" if failure == "ssh" else host) in err
