"""Exercise the installer script and the staged release in a temporary home."""

import hashlib
import json
import os
import platform
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from tbhbdev.install import cli_build, command, stage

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
    test "$HOME/.local/bin/tbhbdev" -ef "$0" || exit 7
    touch "$HOME/hooks-refreshed"
    ;;
  'agent admitted')
    if test -n "${ADMITTED_RC:-}"; then
      echo 'agent admission slot must be owned by the current uid' >&2
      exit "$ADMITTED_RC"
    fi
    echo "${ADMITTED:-0}"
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


def test_script_carries_over_receipt_requirements(home: Path) -> None:
    assert run_install().returncode == 0
    build = home / BUILDS / REVISION
    assert (home / "uv.args").read_text().splitlines() == [
        str(build),
        str(build / "bin"),
        "tool",
        "install",
        "--no-config",
        f"git+{URL}@{REVISION}#subdirectory=factory/cli",
        "--with",
        "one[feature]>=2",
        "--with",
        "two @ git+https://example.com/two@xyz#subdirectory=cli",
    ]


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
    assert not (home / "hooks-refreshed").exists()
    assert "output from uv" in (home / LOG).read_text()
    if failure == "probe":
        assert "guard-gh-poll exited 8: hook probe failed" in result.stderr
    if failure == "revision":
        monkeypatch.setenv("TEST_REVISION", REVISION)
        assert run_install().returncode == 0


@pytest.mark.parametrize(
    ("count", "rc", "remaining"),
    [("0", "", 3), ("1", "", 5), ("error", "", 5), ("0", "1", 5)],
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


COMMIT = "0123456789abcdef" * 2 + "01234567"
VERSION = "0.0.0-0123456789ab"
SCRIPT = """#!/bin/sh
test "$*" = "--version --json" || exit 2
echo '{"schema_version":1,"version":"%s","commit":""}'
"""


@pytest.fixture
def release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A release directory holding a manifest and the asset for a fake linux/amd64."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    return write(tmp_path / "release", VERSION)


def write(root: Path, version: str, *, digest: str | None = None) -> Path:
    root.mkdir(exist_ok=True)
    data = (SCRIPT % version).encode()
    (root / "tbhbdev-next_linux_amd64").write_bytes(data)
    digest = digest or hashlib.sha256(data).hexdigest()
    (root / "SHA256SUMS").write_text(f"{digest}  tbhbdev-next_linux_amd64\n")
    return root


@pytest.mark.parametrize(
    ("system", "machine", "name"),
    [
        ("Darwin", "arm64", "tbhbdev-next_darwin_arm64"),
        ("Darwin", "x86_64", "tbhbdev-next_darwin_amd64"),
        ("Linux", "aarch64", "tbhbdev-next_linux_arm64"),
    ],
)
def test_asset_name_covers_each_platform(system: str, machine: str, name: str) -> None:
    assert stage.asset_name(system, machine) == name


@pytest.mark.parametrize(
    ("system", "machine"), [("Windows", "AMD64"), ("Linux", "riscv64")]
)
def test_unsupported_platform_fails(
    release: Path, monkeypatch: pytest.MonkeyPatch, system: str, machine: str
) -> None:
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(platform, "machine", lambda: machine)
    with pytest.raises(stage.StageError, match="unsupported"):
        stage.stage(COMMIT, release.as_uri())


def test_staged_executable_reports_the_expected_stamp(release: Path) -> None:
    staged = stage.stage(COMMIT, release.as_uri())
    assert staged.stat().st_mode & stat.S_IXUSR
    assert staged.parent.parent == Path(os.environ["HOME"])
    done = subprocess.run(
        [staged, "--version", "--json"], capture_output=True, text=True, check=True
    )
    assert json.loads(done.stdout)["version"] == VERSION


@pytest.mark.parametrize("commit", ["abc", "G" * 40])
def test_bad_commit_fails(release: Path, commit: str) -> None:
    with pytest.raises(stage.StageError, match="commit"):
        stage.stage(commit, release.as_uri())


def test_missing_download_fails_and_leaves_nothing(release: Path) -> None:
    (release / "tbhbdev-next_linux_amd64").unlink()
    with pytest.raises(stage.StageError, match="download"):
        stage.stage(COMMIT, release.as_uri())
    assert list(Path(os.environ["HOME"]).glob("tbhbdev-stage-*")) == []


def test_wrong_checksum_fails(release: Path) -> None:
    write(release, VERSION, digest="0" * 64)
    with pytest.raises(stage.StageError, match="checksum"):
        stage.stage(COMMIT, release.as_uri())


def test_unlisted_asset_fails(release: Path) -> None:
    (release / "SHA256SUMS").write_text("")
    with pytest.raises(stage.StageError, match="checksum"):
        stage.stage(COMMIT, release.as_uri())


def test_wrong_commit_fails(release: Path) -> None:
    write(release, "0.0.0-ffffffffffff")
    with pytest.raises(stage.StageError, match="stamp"):
        stage.stage(COMMIT, release.as_uri())


def test_unrunnable_asset_fails(release: Path) -> None:
    data = b"not an executable"
    (release / "tbhbdev-next_linux_amd64").write_bytes(data)
    (release / "SHA256SUMS").write_text(
        f"{hashlib.sha256(data).hexdigest()}  tbhbdev-next_linux_amd64\n"
    )
    with pytest.raises(stage.StageError, match="stamp"):
        stage.stage(COMMIT, release.as_uri())
