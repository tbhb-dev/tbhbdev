"""Check remote shell guards and bundle verification on a scratch run."""

import hashlib
import stat
import subprocess
import tarfile
from pathlib import Path
from shutil import which
from tempfile import mkdtemp

import pytest

from tbhbdev.agent.decisions import remote_host
from tbhbdev.agent.decisions.remote import (
    remote_cleanup,
    remote_inspection,
    remote_run,
    remote_shell,
)
from tbhbdev.agent.launch.decisions import bootstrap
from tbhbdev.agent.run_host import environment
from tbhbdev.testing.builders.agent_driver_example import write_standalone_fake
from tbhbdev.testing.builders.agent_example import LINUX, settings
from tbhbdev.testing.builders.remote_script_example import execute, no_session


@pytest.mark.parametrize(
    ("archive_state", "exit_code"),
    [("matching", 0), ("changed", 65), ("missing", 65), ("directory", 65)],
)
def test_verify_before_running(
    tmp_path: Path, archive_state: str, exit_code: int
) -> None:
    shipped = tmp_path / "shipped.py"
    shipped.write_text("# shipped\n", encoding="utf-8")
    cli = tmp_path / "run.cli"
    lib = cli / "lib"
    lib.mkdir(parents=True)
    extracted = lib / shipped.name
    extracted.write_text("# edited\n", encoding="utf-8")
    archive = cli / "bundle.tar"
    with tarfile.open(archive, "w") as bundle:
        bundle.add(shipped, arcname=shipped.name)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()

    if archive_state == "changed":
        with archive.open("ab") as output:
            output.write(b"changed")
    elif archive_state in {"missing", "directory"}:
        archive.unlink()
        if archive_state == "directory":
            archive.mkdir()

    script = bootstrap.verify("$d/run.cli", digest) + 'touch "$d/started"\n'
    result = subprocess.run(
        ["/bin/sh", "-c", script], env={"d": str(tmp_path)}, check=False
    )

    assert result.returncode == exit_code
    assert (tmp_path / "started").exists() == (exit_code == 0)
    assert extracted.read_text(encoding="utf-8") == (
        "# shipped\n" if exit_code == 0 else "# edited\n"
    )


@pytest.mark.parametrize(("matching", "exit_code"), [(True, 0), (False, 65)])
def test_secure_scan_sets_mode_and_checks_the_digest(
    tmp_path: Path, *, matching: bool, exit_code: int
) -> None:
    scan = tmp_path / "run.scan.toml"
    scan.write_text("[[rules]]\n", encoding="utf-8")
    scan.chmod(0o644)
    digest = hashlib.sha256(scan.read_bytes()).hexdigest() if matching else "0" * 64

    script = bootstrap.secure_scan("run", digest) + 'touch "$d/checked"\n'
    result = subprocess.run(
        ["/bin/sh", "-c", script], env={"d": str(tmp_path)}, check=False
    )

    assert result.returncode == exit_code
    assert (tmp_path / "checked").exists() == matching
    assert stat.S_IMODE(scan.stat().st_mode) == 0o600


def test_secure_scan_refuses_a_link(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.write_text("[[rules]]\n", encoding="utf-8")
    target.chmod(0o644)
    (tmp_path / "run.scan.toml").symlink_to(target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()

    result = subprocess.run(
        ["/bin/sh", "-c", bootstrap.secure_scan("run", digest)],
        env={"d": str(tmp_path)},
        check=False,
    )

    assert result.returncode == 65
    assert stat.S_IMODE(target.stat().st_mode) == 0o644


@pytest.mark.parametrize("bad", ["file", "symlink", "mode", "socket-link"])
def test_socket_directory_refuses_unsafe_paths(host: Path, bad: str) -> None:
    directory = host / "sockets"
    if bad == "file":
        directory.write_text("file")
    elif bad == "symlink":
        directory.symlink_to(host, target_is_directory=True)
    else:
        directory.mkdir()
        directory.chmod(0o755 if bad == "mode" else 0o700)
        if bad == "socket-link":
            (directory / "agents").symlink_to(host / "elsewhere")
    assert execute(remote_run.read("sample", settings().sockets_dir)).returncode == 65


@pytest.mark.parametrize("suffix", [".keep", ".exit_code.pending"])
def test_exclusive_markers_refuse_symlinks(host: Path, suffix: str) -> None:
    target = host / "other-file"
    target.write_text("preserve")
    path = host / "state/tbhbdev/agent-runs" / ("sample" + suffix)
    path.symlink_to(target)
    write_standalone_fake(
        host / "bin/tmux",
        'import sys\nsys.stderr.write("no server running on example")\nsys.exit(1)\n',
    )
    script = (
        remote_cleanup.keep("sample")
        if suffix == ".keep"
        else remote_run.fallback("sample", settings().sockets_dir)
    )
    assert execute(script).returncode != 0
    assert target.read_text() == "preserve"
    assert path.is_symlink()


def test_scripts_have_fixed_path_socket_and_git_environment() -> None:
    config = settings()
    scripts = [
        remote_run.session("sample", "kill-session", config.sockets_dir),
        remote_run.transfer("sample", config.sockets_dir),
        remote_run.start("sample", config.sockets_dir, LINUX)[2],
        remote_run.read("sample", config.sockets_dir),
        remote_run.read("sample", config.sockets_dir, answer=True),
        remote_run.fallback("sample", config.sockets_dir),
        remote_cleanup.clean(
            "example-org/example-repo",
            "sample",
            "stamp",
            config.sockets_dir,
            force=False,
        ),
    ]
    for script in scripts:
        assert script.startswith("PATH=/usr/bin:/bin:/usr/sbin:/sbin\nexport PATH\n")
        assert 'PATH="$HOME/.local/bin:$PATH"' in script
        assert 'PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"' in script
        assert 'tmux -S "$s/agents" -f /dev/null' in script
        assert "tmux -L" not in script
        assert f"s={config.sockets_dir}\n" in script
    assert " git " not in scripts[-1]
    assert "agent-mirror.lock" not in scripts[-1]
    assert remote_host.installed(LINUX).endswith('"$HOME/.local/bin/tbhbdev" --version')
    assert "-lc" not in remote_run.start("sample", config.sockets_dir, LINUX)[2]


@pytest.mark.parametrize("path", [".private/sockets", "~/.private/sockets"])
def test_socket_home_relative_paths(host: Path, path: str) -> None:
    script = remote_shell.socket_root(path) + 'printf "%s" "$s/agents"\n'
    result = execute(script)
    assert result.returncode == 0
    assert result.stdout.decode() == environment.resolve(str(host), path) + "/agents"


@pytest.mark.parametrize("component", ["state", "tbhbdev", "agent-runs"])
def test_run_directory_symlinks_are_not_followed(host: Path, component: str) -> None:
    root = host / "state/tbhbdev/agent-runs"
    (root / "sample.log").write_text("private marker")
    path = next(p for p in (root, *root.parents) if p.name == component)
    path.rename(host / "private")
    path.symlink_to(host / "private", target_is_directory=True)
    write_standalone_fake(
        host / "bin/tmux",
        'import sys\nsys.stderr.write("no server running on example")\nsys.exit(1)\n',
    )
    result = execute(remote_run.read("sample", settings().sockets_dir))
    assert result.returncode == 65
    assert b"private marker" not in result.stdout


@pytest.mark.parametrize(
    "script",
    [
        "read",
        "fallback",
        "session",
        "keep",
        "clean",
        "log",
        "diff",
        "start",
    ],
)
@pytest.mark.parametrize("owner_kind", ["other", "missing", "symlink"])
def test_owner_check_precedes_every_effect(
    host: Path, script: str, owner_kind: str
) -> None:
    if script == "clean" and owner_kind == "missing":
        no_session(host)
    owner = host / "state/tbhbdev/agent-runs/sample.owner"
    owner.rename(host / "saved-owner")
    if owner_kind == "other":
        owner.write_text("another-owner\n")
    elif owner_kind == "symlink":
        owner.symlink_to(host / "saved-owner")
    sockets_dir = settings().sockets_dir
    scripts = {
        "read": remote_run.read("sample", settings().sockets_dir),
        "fallback": remote_run.fallback("sample", settings().sockets_dir),
        "session": remote_run.session("sample", "kill-session", settings().sockets_dir),
        "keep": remote_cleanup.keep("sample"),
        "clean": remote_cleanup.clean(
            "example-org/example-repo", "sample", "stamp", sockets_dir, force=False
        ),
        "log": remote_inspection.inspect(
            "example-org/example-repo", "sample", limit=10
        ),
        "diff": remote_inspection.inspect(
            "example-org/example-repo", "sample", limit=None
        ),
        "start": remote_run.start("sample", settings().sockets_dir, LINUX)[2],
    }
    result = execute(scripts[script])
    if script == "clean" and owner_kind == "missing":
        assert result.returncode == 0
        assert execute(scripts[script]).returncode == 0
        return
    assert result.returncode == 73
    assert not (host / "sockets").exists()
    assert not (host / "state/tbhbdev/agent-runs/trash").exists()


@pytest.mark.parametrize("verb", ["kill", "clean"])
def test_real_tmux_preserves_longer_session(host: Path, verb: str) -> None:
    tmux = which("tmux", path="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin")
    if tmux is None:
        pytest.skip("tmux is missing")
    (host / "bin/tmux").symlink_to(tmux)
    # Keep the socket below Unix's path limit even with long pytest roots.
    sockets = Path(mkdtemp(prefix="tmux-"))
    command = [tmux, "-S", str(sockets / "agents"), "-f", "/dev/null"]
    state = host / "state/tbhbdev/agent-runs"
    (state / "X.owner").write_text("example-owner\n")
    try:
        for name in ("ag-X", "ag-X2"):
            subprocess.run(
                [*command, "new-session", "-d", "-s", name, "sleep 120"],
                check=True,
            )
        subprocess.run([*command, "kill-session", "-t", "=ag-X"], check=True)
        script = (
            remote_run.session("X", "kill-session", str(sockets))
            if verb == "kill"
            else remote_cleanup.clean(
                "example-org/example-repo",
                "X",
                "stamp",
                str(sockets),
                force=True,
            )
        )
        result = execute(script)
        assert result.returncode == 0, result.stderr
        subprocess.run([*command, "has-session", "-t", "=ag-X2"], check=True)
    finally:
        subprocess.run([*command, "kill-server"], check=False, capture_output=True)
        sockets.rename(host / "sockets")


@pytest.mark.parametrize("xdg", [None, "", "relative/state", "absolute"])
def test_remote_state_matches_run_host(
    host: Path, monkeypatch: pytest.MonkeyPatch, xdg: str | None
) -> None:
    if xdg is None:
        monkeypatch.delenv("XDG_STATE_HOME")
    else:
        monkeypatch.setenv(
            "XDG_STATE_HOME", str(host / "state") if xdg == "absolute" else xdg
        )
    result = execute(remote_shell.ROOT + "printf '%s' \"$d\"")
    expected = host / ("state" if xdg == "absolute" else ".local/state")
    assert result.returncode == 0
    assert result.stdout.decode() == str(expected / "tbhbdev/agent-runs")


def test_locale_precedes_tmux(host: Path) -> None:
    write_standalone_fake(
        host / "bin/tmux",
        "import os, sys\n"
        "assert os.environ['LANG'] == os.environ['LC_ALL'] == 'C'\n"
        "sys.stderr.write('no server running on example')\nsys.exit(1)\n",
    )
    assert execute(remote_run.read("sample", settings().sockets_dir)).returncode == 0
