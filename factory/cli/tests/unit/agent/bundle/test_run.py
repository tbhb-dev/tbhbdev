"""The bundled run entry point records its build under the dispatcher's lock."""

import hashlib
import json
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

import tbhbdev
from tbhbdev import version
from tbhbdev.agent import runfiles
from tbhbdev.agent.bundle import run
from tbhbdev.agent.decisions.cli_bundle import pack

if TYPE_CHECKING:
    import argparse

    from pytest_mock import MockerFixture, MockType

COMMIT = "a" * 40
DIGEST = "b" * 64
OTHER_DIGEST = "c" * 64
PROG = "tbhbdev agent run"
SCAN = '[[rules]]\nid = "tbhb-private-canary"\n'
SCAN_DIGEST = hashlib.sha256(SCAN.encode()).hexdigest()
SCAN_ARGS = ["--scan-sha256", SCAN_DIGEST]


class Dist:
    def read_text(self, name: str) -> str:
        assert name == "direct_url.json"
        return json.dumps({"vcs_info": {"commit_id": COMMIT}, "url": "file:///x"})


class StubRun:
    def __init__(self, files: runfiles.RunFiles) -> None:
        self.files = files


def installed(_name: str) -> Dist:
    return Dist()


def build_path(name: str = "example") -> Path:
    return runfiles.state_home(Path.home()) / "tbhbdev" / "agent-runs" / f"{name}.build"


def shipped_scan(name: str = "example", mode: int = 0o600) -> Path:
    path = build_path(name).with_suffix(".scan.toml")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(SCAN)
    path.chmod(mode)
    return path


@pytest.fixture
def executing(mocker: MockerFixture) -> MockType:
    """The dispatcher's harness execution, which a test may replace."""
    return mocker.patch.object(
        run.dispatcher.execution, "execute", autospec=True, return_value=7
    )


@pytest.fixture
def distribution(mocker: MockerFixture) -> MockType:
    """The installed-distribution lookup, which a test may replace."""
    return mocker.patch.object(
        metadata, "distribution", autospec=True, side_effect=installed
    )


@pytest.fixture
def dispatched(
    mocker: MockerFixture,
    executing: MockType,
    distribution: MockType,
) -> list[tuple[argparse.Namespace, bool]]:
    """Run the real dispatcher checks, stopping before harness execution."""
    calls: list[tuple[argparse.Namespace, bool]] = []
    loaded: list[argparse.Namespace] = []

    def load(args: argparse.Namespace, _tmpdir: Path) -> tuple[StubRun, str]:
        loaded.append(args)
        return StubRun(run.dispatcher.intake.files_for(args.name)), ""

    def execute(active: StubRun, _text: str, *, preflight_only: bool = False) -> int:
        del preflight_only
        calls.append((loaded[-1], active.files.path("build").exists()))
        return 7

    mocker.patch.object(run.dispatcher.intake, "load", autospec=True, side_effect=load)
    mocker.patch.object(
        run.dispatcher.build_info, "line", autospec=True, return_value="tbhbdev"
    )
    executing.side_effect = execute
    assert distribution.call_count == 0
    return calls


@pytest.fixture
def started(
    dispatched: list[tuple[argparse.Namespace, bool]],
    mocker: MockerFixture,
) -> list[tuple[argparse.Namespace, bool]]:
    """As `dispatched`, for a bundle that matches whatever digest it is given."""
    for name in ("example", "other"):
        shipped_scan(name)

    def matches(_lib: Path, _sha256: str) -> bool:
        return True

    mocker.patch.object(run.cli_bundle, "matches", autospec=True, side_effect=matches)
    return dispatched


def test_records_the_build_before_execution(
    started: list[tuple[argparse.Namespace, bool]],
) -> None:
    argv = ["example", "--cli-sha256", DIGEST, "--host", "h", "--steer", *SCAN_ARGS]

    assert run.main(argv, PROG) == 7

    assert json.loads(build_path().read_text()) == {
        "commit": COMMIT,
        "module": tbhbdev.__file__,
        "sha256": DIGEST,
    }
    assert len(started) == 1
    args, existed = started[0]
    assert (args.name, args.host, args.steer, existed) == ("example", "h", True, True)


@pytest.mark.usefixtures("started")
@pytest.mark.parametrize("finished", [True, False])
def test_removes_the_shipped_cli_only_after_a_result(
    monkeypatch: pytest.MonkeyPatch,
    executing: MockType,
    *,
    finished: bool,
) -> None:
    folder = build_path().with_suffix(".cli")
    folder.mkdir(parents=True)
    (folder / "example.txt").write_text("example build")
    monkeypatch.chdir(folder)

    def finish(active: StubRun, _text: str, *, preflight_only: bool = False) -> int:
        del preflight_only
        if finished:
            active.files.write("exit_code", "7\n")
        return 7

    executing.side_effect = finish

    assert (
        run.main(
            ["example", "--host", "example", "--cli-sha256", DIGEST, *SCAN_ARGS], PROG
        )
        == 7
    )
    assert folder.exists() is (not finished)


def test_refused_rerun_preserves_the_build_record(
    started: list[tuple[argparse.Namespace, bool]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        run.main(["example", "--cli-sha256", DIGEST, "--host", "h", *SCAN_ARGS], PROG)
        == 7
    )
    original = build_path().read_bytes()

    assert (
        run.main(
            ["example", "--cli-sha256", OTHER_DIGEST, "--host", "h", *SCAN_ARGS], PROG
        )
        == 1
    )

    assert build_path().read_bytes() == original
    assert "already has an owner" in capsys.readouterr().err
    assert len(started) == 1


@pytest.mark.parametrize("marker", ["rc", "exit_code", "pgid"])
def test_refused_owned_rerun_preserves_the_build_record(
    started: list[tuple[argparse.Namespace, bool]],
    capsys: pytest.CaptureFixture[str],
    marker: str,
) -> None:
    files = runfiles.RunFiles(
        runfiles.state_home(Path.home()) / "tbhbdev" / "agent-runs", "example"
    )
    files.write("owner", "driver\n")
    files.write("build", json.dumps({"sha256": DIGEST}) + "\n")
    files.write(marker, "7\n")
    original = build_path().read_bytes()

    assert (
        run.main(["example", "--owned", "--cli-sha256", OTHER_DIGEST, *SCAN_ARGS], PROG)
        == 1
    )

    assert build_path().read_bytes() == original
    assert "already started" in capsys.readouterr().err
    assert started == []


def test_accepts_the_joined_option_form(
    started: list[tuple[argparse.Namespace, bool]],
) -> None:
    assert run.main([f"--cli-sha256={DIGEST}", "example", "-", *SCAN_ARGS], PROG) == 7

    assert json.loads(build_path().read_text())["sha256"] == DIGEST
    assert (started[0][0].name, started[0][0].request) == ("example", "-")


def test_a_value_after_host_is_not_the_run_name(
    started: list[tuple[argparse.Namespace, bool]],
) -> None:
    assert (
        run.main(
            [
                "--steer",
                "--host",
                "example",
                "--cli-sha256",
                DIGEST,
                "other",
                *SCAN_ARGS,
            ],
            PROG,
        )
        == 7
    )

    assert build_path("other").exists()
    assert not build_path().exists()
    args = started[0][0]
    assert (args.name, args.host, args.steer) == ("other", "example", True)


def test_uses_the_stamp_when_nothing_is_installed(
    started: list[tuple[argparse.Namespace, bool]],
    distribution: MockType,
    mocker: MockerFixture,
) -> None:
    def missing(_name: str) -> Dist:
        raise metadata.PackageNotFoundError

    distribution.side_effect = missing
    mocker.patch.object(version, "build_module", autospec=True, return_value=None)

    assert run.main(["example", "--cli-sha256", DIGEST, *SCAN_ARGS], PROG) == 7

    assert json.loads(build_path().read_text())["commit"] == version.UNKNOWN
    assert len(started) == 1


def test_a_missing_digest_starts_nothing(
    started: list[tuple[argparse.Namespace, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run.main(["example"], PROG) == 1

    assert f"{PROG}: --cli-sha256 is required" in capsys.readouterr().err
    assert not build_path().exists()
    assert started == []


def test_a_digest_option_without_a_value_starts_nothing(
    started: list[tuple[argparse.Namespace, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run.main(["example", "--cli-sha256"], PROG) == 1

    assert "--cli-sha256 is required" in capsys.readouterr().err
    assert started == []


def test_a_missing_name_is_left_to_the_dispatcher(
    started: list[tuple[argparse.Namespace, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run.main(["--cli-sha256", DIGEST], PROG) == 1

    assert f"{PROG}: run name is required" in capsys.readouterr().err
    assert started == []
    assert not build_path().exists()


def test_a_bad_name_is_refused(
    started: list[tuple[argparse.Namespace, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run.main(["../x", "--cli-sha256", DIGEST], PROG) == 1

    assert f"{PROG}: run name" in capsys.readouterr().err
    assert started == []


def test_a_bundle_that_differs_from_its_digest_starts_nothing(
    dispatched: list[tuple[argparse.Namespace, bool]],
    mocker: MockerFixture,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "tbhbdev" / "cli.py"
    source.parent.mkdir()
    source.write_bytes(b"# CLI\n")
    _, digest = pack(
        {"tbhbdev/cli.py": b"# CLI\n"}, {}, identity=COMMIT, distributions={}
    )
    mocker.patch.dict(vars(run.cli_bundle), {"PACKAGE": source.parent})
    (tmp_path / "requirements.txt").write_bytes(b"")
    source.write_bytes(b"# edited\n")

    assert run.main(["example", "--cli-sha256", digest], PROG) == 1

    assert "does not match --cli-sha256" in capsys.readouterr().err
    assert not build_path().exists()
    assert dispatched == []


@pytest.mark.usefixtures("started")
@pytest.mark.parametrize("finished", [True, False])
def test_removes_the_scan_config_only_after_a_result(
    executing: MockType,
    *,
    finished: bool,
) -> None:
    scan = shipped_scan()

    def finish(active: StubRun, _text: str, *, preflight_only: bool = False) -> int:
        del preflight_only
        if finished:
            active.files.write("exit_code", "7\n")
        return 7

    executing.side_effect = finish

    assert run.main(["example", "--cli-sha256", DIGEST, *SCAN_ARGS], PROG) == 7
    assert scan.exists() is (not finished)


@pytest.mark.parametrize("fault", ["missing", "mode", "digest", "link", "no-option"])
def test_a_scan_config_that_fails_its_check_starts_nothing(
    started: list[tuple[argparse.Namespace, bool]],
    capsys: pytest.CaptureFixture[str],
    fault: str,
) -> None:
    scan = shipped_scan(mode=0o644 if fault == "mode" else 0o600)
    args = ["--scan-sha256", "0" * 64 if fault == "digest" else SCAN_DIGEST]
    if fault == "missing":
        scan.unlink()
    if fault == "link":
        target = scan.with_name("target")
        target.write_text(SCAN)
        scan.unlink()
        scan.symlink_to(target)
    if fault == "no-option":
        args = list[str]()

    assert run.main(["example", "--cli-sha256", DIGEST, *args], PROG) == 1

    assert "scan config" in capsys.readouterr().err
    assert not build_path().exists()
    assert started == []
