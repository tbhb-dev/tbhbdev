"""Exercise the installer script against a legacy install in a temporary home."""

import itertools
import os
import plistlib
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from tbhbdev.install import cli_build, command

if TYPE_CHECKING:
    from pathlib import Path

REVISION = "a" * 40
OLD = "b" * 40
URL = "https://example.com/project"
OLD_ENV = ".local/share/uv/tools/tbhbdev"
BUILDS = ".local/share/tbhbdev/builds"
LOG = ".local/state/tbhbdev/install-cli.log"

FAKE_UV = r"""#!/bin/sh
printf '%s\n' "$UV_TOOL_DIR" "$UV_TOOL_BIN_DIR" "$@" > "$HOME/uv.args"
echo 'output from uv' >&2
test "$INSTALL_FAIL" != uv || exit 1
mkdir -p "$UV_TOOL_BIN_DIR"
cat > "$UV_TOOL_BIN_DIR/tbhbdev" <<'EOF'
#!/bin/sh
case "$*" in
  --version) echo "tbhbdev 0 ($TEST_REVISION)" ;;
  guard-gh-poll)
    read -r event && test "$event" = '{}' || exit 9
    if test "$INSTALL_FAIL" = probe; then
      echo 'hook probe failed' >&2
      exit 8
    fi
    ;;
  'install --hooks-only')
    touch "$HOME/hooks-refreshed"
    ;;
  'agent admitted')
    if test -n "${ADMITTED_RC:-}"; then
      echo 'agent admission slot must be owned by the current uid' >&2
      exit "$ADMITTED_RC"
    fi
    echo "${ADMITTED:-0 0}"
    ;;
  *) exit 6 ;;
esac
EOF
chmod +x "$UV_TOOL_BIN_DIR/tbhbdev"
"""


def executable(path: Path, source: str) -> None:
    path.write_text(source)
    path.chmod(0o755)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    live = tmp_path / ".local/bin/tbhbdev"
    legacy = tmp_path / OLD_ENV
    old = legacy / "bin/tbhbdev"
    live.parent.mkdir(parents=True)
    old.parent.mkdir(parents=True)
    executable(old, f'#!/bin/sh\necho "tbhbdev 0 ({OLD})"\n')
    live.symlink_to(old)
    (legacy / "uv-receipt.toml").write_text(
        "[tool]\nrequirements = [\n"
        '  { name = "tbhbdev" },\n'
        '  { name = "one", extras = ["feature"], specifier = ">=2" },\n'
        '  { name = "two", git = "https://example.com/two?subdirectory=cli&rev=xyz" },'
        "\n"
        "]\n"
    )
    executable(live.with_name("uv"), FAKE_UV)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", f"{live.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("TEST_REVISION", REVISION)
    return tmp_path


LIBRARY_ROWS = (
    '  { name = "tbhb-telemetry", git = "https://example.com/project?rev=old",'
    ' subdirectory = "lib/telemetry" },\n'
    '  { name = "tbhb_semconv", git = "https://example.com/project?rev=old",'
    ' subdirectory = "lib/semconv" },\n'
)


def receipt(path: Path, rows: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "[tool]\nrequirements = [\n"
        '  { name = "tbhbdev" },\n'
        '  { name = "one", extras = ["feature"], specifier = ">=2" },\n'
        f"{rows}]\n"
    )


def run_install() -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/bin/sh", "-c", cli_build.script(REVISION, URL)],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("system_python", [True, False])
def test_script_uses_checkout_uv_pin(
    home: Path, monkeypatch: pytest.MonkeyPatch, *, system_python: bool
) -> None:
    checkout = home / "checkout"
    working = checkout / "subdir"
    working.mkdir(parents=True)
    (checkout / ".git").touch()
    monkeypatch.chdir(working)
    (checkout / "mise.toml").write_text('[tools]\nuv = "1.2.3"\n')
    data = home / "mise"
    monkeypatch.setenv("MISE_DATA_DIR", str(data))
    pinned = data / "installs/uv/1.2.3/bin/uv"
    pinned.parent.mkdir(parents=True)
    executable(pinned, FAKE_UV)
    account_bin = home / ".local/bin"
    executable(account_bin / "uv", "#!/bin/sh\nexit 1\n")
    if not system_python:
        executable(account_bin / "python3", "#!/bin/sh\nexit 1\n")
        (home / OLD_ENV / "bin/python").symlink_to(sys.executable)

    assert run_install().returncode == 0
    assert os.access(home / BUILDS / REVISION / "bin/tbhb-op-admin", os.X_OK)


def test_script_carries_over_receipt_requirements(home: Path) -> None:
    assert run_install().returncode == 0
    build = home / BUILDS / REVISION
    assert (home / "uv.args").read_text().splitlines() == [
        str(build),
        str(build / "bin"),
        "tool",
        "install",
        "--no-config",
        "--no-sources",
        f"git+{URL}@{REVISION}#subdirectory=factory/cli",
        "--with",
        f"tbhb-telemetry @ git+{URL}@{REVISION}#subdirectory=lib/telemetry",
        "--with",
        f"tbhb-semconv @ git+{URL}@{REVISION}#subdirectory=lib/semconv",
        "--with",
        "one[feature]>=2",
        "--with",
        "two @ git+https://example.com/two@xyz#subdirectory=cli",
    ]


def test_script_drops_stale_library_pins_from_the_receipt(home: Path) -> None:
    receipt(home / OLD_ENV / "uv-receipt.toml", LIBRARY_ROWS)
    assert run_install().returncode == 0
    args = (home / "uv.args").read_text().splitlines()[2:]
    withs = [b for a, b in itertools.pairwise(args) if a == "--with"]
    assert withs == [
        f"tbhb-telemetry @ git+{URL}@{REVISION}#subdirectory=lib/telemetry",
        f"tbhb-semconv @ git+{URL}@{REVISION}#subdirectory=lib/semconv",
        "one[feature]>=2",
    ]


@pytest.mark.parametrize("retained_has_libraries", [True, False])
def test_retained_build_ignores_library_rows(
    home: Path, *, retained_has_libraries: bool
) -> None:
    build = home / BUILDS / REVISION
    (build / "bin").mkdir(parents=True)
    executable(
        build / "bin/tbhbdev",
        '#!/bin/sh\ncase "$*" in\n'
        f'  --version) echo "tbhbdev 0 ({REVISION})" ;;\n'
        "  guard-gh-poll) cat >/dev/null ;;\n"
        "esac\n",
    )
    (build / ".verified").touch()
    receipt(build / "uv-receipt.toml", LIBRARY_ROWS if retained_has_libraries else "")
    receipt(
        home / OLD_ENV / "uv-receipt.toml",
        "" if retained_has_libraries else LIBRARY_ROWS,
    )
    result = run_install()
    assert result.returncode == 0, result.stderr
    assert "different extra requirements" not in result.stderr
    assert not (home / "uv.args").exists()


def test_script_resolves_workspace_libraries_from_the_revision(home: Path) -> None:
    assert run_install().returncode == 0
    args = (home / "uv.args").read_text().splitlines()[2:]
    revision = f"git+{URL}@{REVISION}"
    # The CLI's workspace-only sources cannot resolve outside the monorepo.
    assert "--no-sources" in args
    assert f"{revision}#subdirectory=factory/cli" in args
    assert f"tbhb-telemetry @ {revision}#subdirectory=lib/telemetry" in args
    assert f"tbhb-semconv @ {revision}#subdirectory=lib/semconv" in args


def test_cli_switches_live_link(home: Path, capfd: pytest.CaptureFixture[str]) -> None:
    assert command.main(["cli", REVISION], "tbhbdev install") == 0
    live = home / ".local/bin/tbhbdev"
    assert live.readlink() == home / BUILDS / REVISION / "bin/tbhbdev"
    old = home / OLD_ENV / "bin/tbhbdev"
    assert (home / BUILDS / "previous").readlink() == old
    assert old.exists()
    assert (home / "hooks-refreshed").is_file()
    assert capfd.readouterr().out.split()[:3] == [OLD, REVISION, "ok"]


@pytest.mark.parametrize("failure", ["uv", "probe", "revision"])
def test_failed_build_keeps_live_link(
    home: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    monkeypatch.setenv("INSTALL_FAIL", failure)
    monkeypatch.setenv("TEST_REVISION", OLD if failure == "revision" else REVISION)
    result = run_install()
    assert result.returncode != 0
    assert result.stdout.split()[:3] == [OLD, OLD, "failed"]
    assert (home / ".local/bin/tbhbdev").readlink() == home / OLD_ENV / "bin/tbhbdev"
    assert (home / "hooks-refreshed").exists() == (failure == "probe")
    assert "output from uv" in (home / LOG).read_text()
    if failure == "probe":
        assert "guard-gh-poll exited 8: hook probe failed" in result.stderr
    if failure == "revision":
        monkeypatch.setenv("TEST_REVISION", REVISION)
        assert run_install().returncode == 0


@pytest.mark.parametrize(
    ("count", "rc", "remaining"),
    [
        ("0 0", "", 3),
        ("0 1", "", 3),
        ("1 1", "", 5),
        ("1 0", "", 5),
        ("error", "", 5),
        ("0 0", "1", 5),
    ],
)
def test_prunes_only_with_zero_admitted_runs(
    home: Path, monkeypatch: pytest.MonkeyPatch, count: str, rc: str, remaining: int
) -> None:
    builds = home / BUILDS
    for number in range(4):
        build = builds / f"{number:040x}"
        build.mkdir(parents=True)
        os.utime(build, (number, number))
    monkeypatch.setenv("ADMITTED", count)
    monkeypatch.setenv("ADMITTED_RC", rc)
    assert run_install().returncode == 0
    assert len([build for build in builds.iterdir() if build.is_dir()]) == remaining
    assert "Traceback" not in (home / LOG).read_text()
    for revision in (f"{2:040x}", f"{3:040x}", REVISION):
        assert (builds / revision).is_dir()


def test_prune_keeps_the_build_a_shim_uses(home: Path) -> None:
    builds = home / BUILDS
    for number in range(4):
        build = builds / f"{number:040x}"
        (build / "bin").mkdir(parents=True)
        executable(build / "bin/tbhbdev", f'#!/bin/sh\necho "tbhbdev 0 ({OLD})"\n')
        os.utime(build, (number, number))
    used = builds / f"{0:040x}"
    (home / ".local/bin/tbhbdev").unlink()
    (home / ".local/bin/tbhbdev").symlink_to(used / "bin/tbhbdev")
    assert run_install().returncode == 0
    assert (builds / "previous").readlink() == used / "bin/tbhbdev"
    assert sorted(build.name for build in builds.iterdir() if build.is_dir()) == [
        f"{0:040x}",
        f"{3:040x}",
        REVISION,
    ]


def test_admin_launch_agent(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(home)
    config = home / ".config/tbhbdev/config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('[op]\nadmin_email = "agent-admin@example.org"\n')
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config.parent.parent))
    launchctl = home / "launchctl"
    executable(
        launchctl,
        '#!/bin/sh\necho "$@" >> "$HOME/jobs"\n'
        'if test "$1" = bootout; then touch "$HOME/unloading"; '
        'elif test -f "$HOME/unloading"; then rm "$HOME/unloading"; exit 5; fi\n',
    )
    script = (
        cli_build.script(REVISION, URL)
        .replace('sys.platform != "darwin"', "False")
        .replace("/bin/launchctl", str(launchctl))
    )
    plist = home / "Library/LaunchAgents/dev.tbhb.op-admin-keepalive.plist"
    for _ in range(2):
        plist.unlink(missing_ok=True)
        subprocess.run(["/bin/sh", "-c", script], check=True)
        assert plist.exists()
    assert not (home / ".local/bin/op-admin-signin").exists()
    assert (home / "jobs").read_text().count("bootstrap gui/") == 4
    job = plistlib.loads(plist.read_bytes())
    assert job["StartInterval"] == 600
    args = job["ProgramArguments"]
    wrapper = home / BUILDS / REVISION / "bin/tbhb-op-admin"
    assert args[-2] == str(wrapper)
    for code in (0, 3):
        executable(
            wrapper,
            '#!/bin/sh\ntest "$*" = whoami || exit 1\n'
            f"echo hidden\necho hidden >&2\nexit {code}\n",
        )
        result = subprocess.run(args, capture_output=True, check=True)
        assert not result.stdout
        assert not result.stderr
    log = home / ".local/state/tbhb/guard/op-admin-keepalive.log"
    assert [line.split(" ", 1)[1] for line in log.read_text().splitlines()] == [
        "success",
        "session lapsed: run /Users/opadmin/.local/bin/op-admin-signin once",
    ]


def test_private_admin_install(home: Path) -> None:
    script = cli_build.script(REVISION, URL).replace(
        'pwd.getpwuid(os.getuid()).pw_name == "opadmin"', "True"
    )
    subprocess.run(["/bin/sh", "-c", script], check=True)
    for name, function in (
        ("tbhb-op-admin", "authorize"),
        ("op-admin-signin", "signin"),
    ):
        entry = home / ".local/bin" / name
        assert entry.stat().st_mode & 0o777 == 0o700
        source = entry.read_text()
        assert "exec /usr/bin/env -i HOME=/Users/opadmin PATH=/usr/bin:/bin " in source
        assert f"a.{function}()" in source
