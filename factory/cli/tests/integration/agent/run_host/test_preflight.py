"""Host orchestration with fake credentials and disposable launch processes."""

import dataclasses
import os
import shutil
import stat
from pathlib import Path
from typing import TYPE_CHECKING

import httpx2
import pytest

from tbhbdev.agent import review_post
from tbhbdev.agent.bundle import home
from tbhbdev.agent.model import (
    Harness,
    Invalid,
)
from tbhbdev.agent.run_host import harness as host_harness
from tbhbdev.agent.run_host import paths as host_paths
from tbhbdev.agent.run_host import preflight as host_preflight
from tbhbdev.bazel import bazel_launchers
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import make_run

__all__ = ["pytestmark"]

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_mock import MockerFixture, MockType

    from tbhbdev.agent.run_host import state

RESOLVE = host_tools.resolve
pytestmark = pytest.mark.usefixtures("host_run")


@pytest.fixture(autouse=True)
def no_host_bazel(mocker: MockerFixture) -> MockType:
    """Keep the host's own Bazel out of the exact PATH assertions."""
    return mocker.patch.object(
        bazel_launchers, "find_real", autospec=True, return_value=None
    )


@pytest.mark.parametrize("missing", ["reviews_app_client_id", "reviews_app_pem"])
def test_preflight_refuses_review_without_app_references(
    tmp_path: Path, missing: str
) -> None:
    run = make_run(tmp_path, profile="review", commit="0" * 40)
    original = run.settings.credentials[0]
    references = dataclasses.replace(
        original,
        reviews_app_client_id=None
        if missing == "reviews_app_client_id"
        else original.reviews_app_client_id,
        reviews_app_pem=None
        if missing == "reviews_app_pem"
        else original.reviews_app_pem,
    )
    run = dataclasses.replace(
        run, settings=dataclasses.replace(run.settings, credentials=(references,))
    )
    with pytest.raises(Invalid) as caught:
        host_preflight.preflight(run)
    assert str(caught.value) == "reviews App credentials are not configured"


def test_preflight_checks_the_requested_accounts_app(tmp_path: Path) -> None:
    run = make_run(tmp_path, profile="review", commit="0" * 40)
    references = run.settings.credentials[0]
    other = dataclasses.replace(references, account="ops", reviews_app_pem=None)
    run = dataclasses.replace(
        run,
        settings=dataclasses.replace(run.settings, credentials=(other, references)),
    )
    host_preflight.preflight(run)


def test_preflight_announces_access(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run = make_run(
        tmp_path,
        authorized_by="tbhb-dev/example-repo#1",
    )
    host_preflight.preflight(run)
    expected = "unsandboxed full access authorized_by=tbhb-dev/example-repo#1\n"
    assert capsys.readouterr().err == expected
    assert run.files.path("log").read_text() == expected


@pytest.mark.parametrize(
    ("harness", "profile"), [("codex", None), ("claude", "primary")]
)
@pytest.mark.parametrize("shipped", [False, True])
def test_preflight_run_path(
    tmp_path: Path,
    mocker: MockerFixture,
    harness: str,
    profile: str | None,
    *,
    shipped: bool,
) -> None:
    run = make_run(tmp_path, harness=harness, claude_profile=profile, reason="example")
    bundle = tmp_path / "state with spaces/agent-runs/n.cli" if shipped else None
    if bundle is not None:
        target = str(bundle / "lib/tbhbdev/__init__.py")
        mocker.patch.object(home, "module_file", autospec=True, return_value=target)
    inherited = str(tmp_path / "inherited")
    mocker.patch.dict(os.environ, {"PATH": inherited})
    account_path = (
        f"{run.home}/.local/bin:{run.home}/.local/gh-bin:"
        f"{run.home}/.bun/bin:{run.home}/.npm-global/bin:"
        "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    )
    prefix = f"{bundle}/bin:" if shipped else ""
    expected_log = [f"run-path: tbhbdev={bundle}/bin/tbhbdev"] if shipped else []

    host_preflight.preflight(run)
    value, _ = host_preflight.resolve_harness(run, host_paths.planned_paths(run))
    assert value.tool_path == prefix + account_path
    assert value.env["PATH"] == f"{prefix}{inherited}:{account_path}"
    assert [
        line
        for line in run.files.path("log").read_text().splitlines()
        if line.startswith("run-path:")
    ] == expected_log


@pytest.mark.parametrize("harness", ["codex", "claude"])
def test_run_path_starts_with_the_bazel_launchers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_host_bazel: MockType,
    harness: str,
) -> None:
    run = make_run(
        tmp_path,
        harness=harness,
        claude_profile="primary" if harness == "claude" else None,
        reason="example",
    )
    real = tmp_path / "inherited" / "bazelisk"
    real.parent.mkdir()
    real.write_text("#!/bin/sh\n", encoding="utf-8")
    real.chmod(0o755)
    monkeypatch.setenv("PATH", str(real.parent))
    no_host_bazel.return_value = str(real)

    value, _ = host_preflight.resolve_harness(run, host_paths.planned_paths(run))

    launchers = str(run.tmpdir / "bazel-launchers")
    assert value.env["PATH"].split(":")[0] == launchers
    assert value.tool_path.split(":")[0] == launchers
    assert str(real) in (run.tmpdir / "bazel-launchers" / "bazel").read_text()


def test_run_path_without_bazel_adds_no_launchers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path, reason="example")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    value, _ = host_preflight.resolve_harness(run, host_paths.planned_paths(run))

    assert "bazel-launchers" not in value.env["PATH"]
    assert "bazel-launchers" not in value.tool_path
    assert not (run.tmpdir / "bazel-launchers").exists()


@pytest.mark.parametrize("harness", Harness)
@pytest.mark.parametrize("profile", ["build", "review"])
def test_unsandboxed_preflight_launches_every_harness(
    tmp_path: Path, harness: Harness, profile: str
) -> None:
    run = make_run(
        tmp_path,
        harness=harness.value,
        profile=profile,
        commit="0" * 40 if profile == "review" else None,
        claude_profile="primary" if harness is Harness.CLAUDE else None,
        reason="operator approval",
        timeout=900,
        unsandboxed=True,
        authorized_by="operator-chat-2026-11-15",
    )
    host_preflight.preflight(run)


@pytest.mark.parametrize("missing", [False, True])
@pytest.mark.parametrize("configured", [False, True])
def test_unsandboxed_codex_uses_account_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    *,
    missing: bool,
    configured: bool,
) -> None:
    mocker.patch.object(host_tools, "resolve", autospec=True, side_effect=RESOLVE)
    run = make_run(tmp_path, unsandboxed=True, authorized_by="operator-chat-2026-11-15")
    account_dirs = tuple(
        path
        for path in host_tools.account_path(str(run.home))
        if Path(path).is_relative_to(run.home)
    )
    mocker.patch.object(
        host_tools, "account_path", autospec=True, return_value=account_dirs
    )
    directory = run.home / ".local/bin"
    directory.mkdir(parents=True)
    binary = directory / "codex"
    if not missing:
        binary.write_bytes(b"binary")
        binary.chmod(0o755)
    inherited_path = str(tmp_path / "empty") if configured else str(directory)
    monkeypatch.setenv("PATH", inherited_path)
    sandbox_path = dataclasses.replace(
        run.settings.sandbox.path, linux=(str(directory),)
    )
    sandbox = dataclasses.replace(run.settings.sandbox, path=sandbox_path)
    run = dataclasses.replace(
        run, settings=dataclasses.replace(run.settings, sandbox=sandbox)
    )

    if missing:
        with pytest.raises(Invalid) as caught:
            host_preflight.resolve_harness(run, host_paths.planned_paths(run))
        search_path = ":".join(
            (inherited_path, *host_tools.account_path(str(run.home)))
        )
        assert (
            str(caught.value)
            == f"host executable codex was not found on PATH {search_path}"
        )
    else:
        value, executable = host_preflight.resolve_harness(
            run, host_paths.planned_paths(run)
        )
        assert executable == str(binary)
        assert value.env["PATH"].split(":")[0] == inherited_path
        assert str(directory) in value.env["PATH"].split(":")


@pytest.mark.parametrize("harness", Harness)
@pytest.mark.parametrize("profile", ["build", "review"])
@pytest.mark.parametrize(
    "directory", [".local/bin", ".local/gh-bin", ".bun/bin", ".npm-global/bin"]
)
def test_full_access_finds_every_harness_in_the_run_accounts_directories(
    tmp_path: Path,
    mocker: MockerFixture,
    harness: Harness,
    profile: str,
    directory: str,
) -> None:
    mocker.patch.object(host_tools, "resolve", autospec=True, side_effect=RESOLVE)
    run = make_run(
        tmp_path,
        unsandboxed=True,
        authorized_by=None,
        harness=harness.value,
        profile=profile,
        commit="0" * 40 if profile == "review" else None,
        claude_profile="primary" if harness is Harness.CLAUDE else None,
        reason="test run",
        timeout=900,
    )
    name = harness.value
    binary = run.home / directory / name
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"binary")
    binary.chmod(0o755)
    inherited = str(tmp_path / "empty")
    mocker.patch.dict(os.environ, {"PATH": inherited})
    value, executable = host_preflight.resolve_harness(
        run, host_paths.planned_paths(run)
    )
    assert executable == str(binary)
    assert value.env["PATH"] == ":".join(
        (inherited, *host_tools.account_path(str(run.home)))
    )
    assert not run.files.path("log").exists()


@pytest.mark.parametrize("harness", Harness)
def test_full_access_keeps_the_mise_shim_refusal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    harness: Harness,
) -> None:
    mocker.patch.object(host_tools, "resolve", autospec=True, side_effect=RESOLVE)
    run = make_run(
        tmp_path,
        unsandboxed=True,
        harness=harness.value,
        timeout=900,
        claude_profile="primary" if harness is Harness.CLAUDE else None,
        reason="test run",
    )
    directory = run.home / ".local/share/mise/shims"
    directory.mkdir(parents=True)
    name = harness.value
    binary = directory / name
    binary.write_bytes(b"binary")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", str(directory))
    with pytest.raises(Invalid, match=f"host executable {name} is a mise shim"):
        host_preflight.resolve_harness(run, host_paths.planned_paths(run))


def fake_mise(directory: Path, *, fail: bool = False) -> Path:
    """A `mise` that records each call and, unless it fails, installs ruff 1.2.3."""
    calls = directory / "mise-calls"
    script = directory / "bin/mise"
    script.parent.mkdir(parents=True, exist_ok=True)
    install = (
        'echo "mise install failed: no network" >&2\nexit 7\n'
        if fail
        else f"mkdir -p {directory}/data/installs/ruff/1.2.3\n"
        f"printf '#!/bin/sh\\n' > {directory}/data/installs/ruff/1.2.3/ruff\n"
        f"chmod +x {directory}/data/installs/ruff/1.2.3/ruff\n"
    )
    head = f'#!/bin/sh\nPATH=/usr/bin:/bin\necho "$PWD $*" >> {calls}\n'
    script.write_text(head + install)
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return calls


@pytest.mark.parametrize("profile", ["build", "review"])
def test_every_profile_installs_the_checkouts_pins_before_its_harness_starts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(
        tmp_path, profile=profile, commit="0" * 40 if profile == "review" else None
    )
    paths = preparation(run).paths
    (Path(paths.worktree) / "mise.toml").write_text('[tools]\nruff = "1.2.3"\n')
    calls = fake_mise(tmp_path)
    monkeypatch.setenv("MISE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    value, _ = host_preflight.resolve_harness(run, paths)
    installed = tmp_path / "data/installs/ruff/1.2.3/ruff"
    assert calls.read_text() == f"{paths.worktree} install\n"
    assert shutil.which("ruff", path=value.env["PATH"]) == str(installed)


def test_a_failed_pin_install_refuses_the_run_with_the_install_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(tmp_path, profile="review", commit="0" * 40)
    paths = preparation(run).paths
    (Path(paths.worktree) / "mise.toml").write_text('[tools]\nruff = "1.2.3"\n')
    fake_mise(tmp_path, fail=True)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    with pytest.raises(Invalid) as caught:
        host_preflight.resolve_harness(run, paths)
    assert str(caught.value) == (
        f"could not install the mise pins in {paths.worktree}: "
        "mise install exited 7: mise install failed: no network"
    )


def test_build_harness_prefers_the_tools_pinned_by_its_checkout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(tmp_path)
    paths = preparation(run).paths
    (Path(paths.worktree) / "mise.toml").write_text('[tools]\nruff = "1.2.3"\n')
    fake_mise(tmp_path / "mise")
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("MISE_DATA_DIR", str(tmp_path / "mise/data"))
    account = run.home / ".local/bin/ruff"
    account.parent.mkdir(parents=True, exist_ok=True)
    account.write_text("#!/bin/sh\n")
    account.chmod(0o755)
    monkeypatch.setenv("PATH", f"{account.parent}:{tmp_path}/mise/bin")
    value, _ = host_preflight.resolve_harness(run, paths)
    pinned = tmp_path / "mise/data/installs/ruff/1.2.3/ruff"
    assert shutil.which("ruff", path=value.tool_path) == str(pinned)
    assert shutil.which("ruff", path=value.env["PATH"]) == str(pinned)


def test_full_access_is_available_behind_the_existing_gate(
    tmp_path: Path, preparation: Callable[[state.Run], state.Prepared]
) -> None:
    run = make_run(
        tmp_path,
        unsandboxed=True,
        authorized_by="tbhb-dev/example-repo#1",
        reason="isolated host",
    )
    host_preflight.preflight(run)
    prepared = preparation(run)
    run.files.write("prompt", "probe")
    value, executable = host_preflight.resolve_harness(run, prepared.paths)
    command = host_harness.harness_command(run, prepared, value, executable)
    assert command[command.index("-s") + 1] == "danger-full-access"
    assert not any(arg.startswith("permissions.") for arg in command)


@pytest.mark.parametrize("mise_only", [False, True])
def test_review_host_without_gitleaks_fails_readiness_and_provisioned_host_posts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    *,
    mise_only: bool,
) -> None:
    home = tmp_path / "account-home"
    account_bin = home / ".local/bin"
    account_bin.mkdir(parents=True)
    empty = tmp_path / "empty"
    empty.mkdir()
    for var in ("MISE_DATA_DIR", "XDG_DATA_HOME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", str(empty))
    mocker.patch.object(host_tools, "resolve", autospec=True, side_effect=RESOLVE)
    mocker.patch.object(host_tools, "search", autospec=True, return_value=str(empty))
    mocker.patch.object(
        host_tools, "account_path", autospec=True, return_value=(str(account_bin),)
    )
    codex = account_bin / "codex"
    codex.write_bytes(b"binary")
    codex.chmod(0o755)
    run = make_run(tmp_path, profile="review", commit="0" * 40)

    with pytest.raises(Invalid, match="gitleaks was not found"):
        host_preflight.preflight(run)

    if mise_only:
        installed = home / ".local/share/mise/installs/gitleaks/8.30.1/gitleaks"
        installed.parent.mkdir(parents=True)
        installed.write_text("#!/bin/sh\nexit 0\n")
        installed.chmod(0o755)
    else:
        installed = home / ".local/share/tbhbdev/gitleaks/8.30.1/gitleaks"
        installed.parent.mkdir(parents=True)
        installed.write_text("#!/bin/sh\nexit 0\n")
        installed.chmod(0o755)
        (account_bin / "gitleaks").symlink_to(installed)

    host_preflight.preflight(run)

    scan = mocker.patch.object(
        review_post.review_doc.pr_prose.publish.secret_scan, "scan", autospec=True
    )
    body = (
        "## Summary\n\nThe change preserves existing behavior.\n\n"
        "## Verification\n\n- Read the diff.\n\n"
        f"<!-- tbhb-review v2 {'0' * 64} -->\n"
    )
    mocker.patch.object(
        review_post,
        "validate",
        autospec=True,
        return_value=({"event": "COMMENT"}, body),
    )
    mocker.patch.object(
        review_post.review_doc, "check_review", autospec=True, return_value=[]
    )
    request = mocker.patch.object(
        httpx2,
        "request",
        autospec=True,
        return_value=httpx2.Response(
            201,
            json={"id": 99},
            request=httpx2.Request(
                "POST", "https://api.github.com/repos/o/r/pulls/7/reviews"
            ),
        ),
    )
    sub = review_post.Submission("github.com/o/r", 7, "", "0" * 40, "", tmp_path, "GO")

    assert review_post.create(sub, review_post.checked(sub), "minted", run) == 99
    assert scan.call_args.kwargs["gitleaks"] == str(installed.resolve())
    request.assert_called_once()
