"""Local and dedicated Docker engine verification tests for `o11y validate`."""

import socket
import stat
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from tbhbops_cli import cli
from tbhbops_cli.o11y import filesystem
from tbhbops_cli.o11y import validate as validation
from tbhbops_cli.o11y.runner import Result
from tbhbops_cli.testing.o11y_fixture import Fake, world
from tbhbops_cli.testing.o11y_validate_fixture import (
    ValidationRunner,
    validate_run,
    validation_fixture,
)


def test_validate_nonlocal_and_no_api_pin() -> None:
    fs = validation_fixture()
    runner = ValidationRunner({2: Result(0, "tcp://remote:2375")})
    code, out, err = validate_run(fs, runner)
    assert (code, err) == (1, "")
    assert (
        "FAIL local engine: the Docker context does not use "
        "this machine's own daemon socket\n"
    ) in out
    assert len(runner.calls) == 2
    assert "remote" not in out
    fs = validation_fixture()
    runner = ValidationRunner({4: Result(0, "1.43")})
    assert validate_run(fs, runner)[0] == 0
    assert all("DOCKER_API_VERSION" not in env for _, env, _ in runner.calls)


def test_local_runner_exact_contract() -> None:
    fs = validation_fixture()
    runner = ValidationRunner()
    system = replace(world(fs), runner=runner, platform="darwin", hostname="operator")
    env = {"HOME": "/operator", "PATH": "/bin"}
    assert validation.local_engine(system, env) is None
    before = {"HOME": "/operator", "PATH": "/bin"}
    assert runner.calls == [
        (["docker", "context", "show"], before, 60),
        (
            [
                "docker",
                "context",
                "inspect",
                "--format",
                "{{.Endpoints.docker.Host}}",
                "default",
            ],
            before,
            60,
        ),
        (["docker", "info", "--format", "{{.Name}}|{{.OperatingSystem}}"], before, 60),
        (["docker", "version", "--format", "{{.Server.MinAPIVersion}}"], before, 60),
    ]
    assert env == before | {"DOCKER_API_VERSION": "1.44"}


@pytest.mark.parametrize("endpoint", ["unix:///missing.sock", "unix:///regular.sock"])
def test_local_socket_must_exist_and_be_socket(endpoint: str) -> None:
    fs = validation_fixture()
    fs.modes[Path("/regular.sock")] = stat.S_IFREG | 0o600
    runner = ValidationRunner({2: Result(0, endpoint)})
    code, out, err = validate_run(fs, runner)
    assert (code, err) == (1, "")
    assert "FAIL local engine:" in out
    assert len(runner.calls) == 2


def test_local_platform_identity_and_no_environment() -> None:
    fs = validation_fixture()
    runner = ValidationRunner({3: Result(0, "operator|Ubuntu\n")})
    system = replace(
        world(fs), runner=runner, platform="linux", engine_hostname="operator"
    )
    assert validation.local_engine(system, {}) is None
    runner = ValidationRunner({3: Result(0, "wrong|Ubuntu\n")})
    assert (
        validation.local_engine(replace(system, runner=runner), {})
        == "the engine is not this machine's own"
    )


@pytest.mark.parametrize(
    ("platform", "endpoint", "env"),
    [
        ("linux", "unix:///run/docker.sock", {}),
        ("darwin", "unix:///operator/.docker/run/docker.sock", {"HOME": "/operator"}),
        ("darwin", "unix:///.docker/run/docker.sock", {}),
    ],
)
def test_local_alternative_socket(
    platform: str, endpoint: str, env: dict[str, str]
) -> None:
    fs = validation_fixture()
    fs.modes[Path(endpoint.removeprefix("unix://"))] = stat.S_IFSOCK | 0o600
    runner = ValidationRunner({2: Result(0, endpoint), 3: Result(0, "operator|Ubuntu")})
    if platform == "darwin":
        runner.replacements[3] = Result(0, "docker-desktop|Docker Desktop")
    system = replace(
        world(fs), runner=runner, platform=platform, engine_hostname="operator"
    )
    problem = validation.local_engine(system, env)
    if endpoint == "unix:///.docker/run/docker.sock":
        assert (
            problem
            == "the Docker context does not use this machine's own daemon socket"
        )
    else:
        assert problem is None


@pytest.mark.parametrize("mode", [None, stat.S_IFLNK, stat.S_IFREG])
def test_local_default_socket_refusals(mode: int | None) -> None:
    fs = validation_fixture()
    path = Path("/var/run/docker.sock")
    if mode is None:
        del fs.modes[path]
    else:
        fs.modes[path] = mode | 0o600
    runner = ValidationRunner()
    code, out, err = validate_run(fs, runner)
    assert (code, err) == (1, "")
    assert (
        "FAIL local engine: the Docker context does not use "
        "this machine's own daemon socket\n" in out
    )
    assert len(runner.calls) == 2


def test_local_socket_symlinked_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    actual = tmp_path / "actual"
    actual.mkdir()
    home = tmp_path / "home"
    home.symlink_to(actual, target_is_directory=True)
    directory = actual / ".docker/run"
    directory.mkdir(parents=True)
    path = home / ".docker/run/docker.sock"
    monkeypatch.chdir(directory)
    if sys.platform != "win32":
        with socket.socket(socket.AF_UNIX) as daemon:
            daemon.bind("docker.sock")
            fs = filesystem.LocalFilesystem()
            assert fs.socket_lstat(path) == (directory / "docker.sock").lstat()
            runner = ValidationRunner({2: Result(0, f"unix://{path}")})
            system = replace(
                world(Fake()), filesystem=fs, runner=runner, platform="darwin"
            )
            assert validation.local_engine(system, {"HOME": str(home)}) is None


DEDICATED = "unix:///run/dind/docker.sock"


def dedicated_fixture() -> tuple[Fake, ValidationRunner, cli.System]:
    fs = validation_fixture()
    fs.modes[Path("/run/dind/docker.sock")] = stat.S_IFSOCK | 0o600
    runner = ValidationRunner(
        {2: Result(0, DEDICATED + "\n"), 5: Result(0, "bridge\nhost\nnone\n")}
    )
    return fs, runner, replace(world(fs), runner=runner, platform="linux")


def test_dedicated_metadata_contract() -> None:
    _, runner, system = dedicated_fixture()
    env = {"PATH": "/bin"}
    assert validation.local_engine(system, env, dedicated=DEDICATED) is None
    before = {"PATH": "/bin", "DOCKER_HOST": DEDICATED}
    assert runner.calls == [
        (["docker", "context", "show"], before, 60),
        (
            [
                "docker",
                "context",
                "inspect",
                "--format",
                "{{.Endpoints.docker.Host}}",
                "default",
            ],
            before,
            60,
        ),
        (["docker", "ps", "-aq"], before, 60),
        (["docker", "volume", "ls", "-q"], before, 60),
        (["docker", "network", "ls", "--format", "{{.Name}}"], before, 60),
        (["docker", "version", "--format", "{{.Server.MinAPIVersion}}"], before, 60),
    ]
    assert env == before | {"DOCKER_API_VERSION": "1.44"}


@pytest.mark.parametrize(
    ("index", "result", "expected"),
    [
        (
            1,
            Result(0, "other"),
            "the dedicated engine requires the default Docker context",
        ),
        (
            2,
            Result(0, "unix:///other.sock"),
            "the Docker endpoint does not match the dedicated engine",
        ),
        (
            3,
            Result(0, "stopped-container\n"),
            "the dedicated engine already holds containers",
        ),
        (4, Result(0, "orphan-volume\n"), "the dedicated engine already holds volumes"),
        (
            5,
            Result(0, "bridge\ncustom\n"),
            "the dedicated engine already holds custom networks",
        ),
    ],
)
def test_dedicated_metadata_refusal(index: int, result: Result, expected: str) -> None:
    _, runner, system = dedicated_fixture()
    runner.replacements[index] = result
    assert validation.local_engine(system, {}, dedicated=DEDICATED) == expected
    assert len(runner.calls) == 5


@pytest.mark.parametrize("socket", [None, stat.S_IFREG | 0o600])
def test_dedicated_metadata_socket(socket: int | None) -> None:
    fs, _, system = dedicated_fixture()
    if socket is None:
        del fs.modes[Path("/run/dind/docker.sock")]
    else:
        fs.modes[Path("/run/dind/docker.sock")] = socket
    assert (
        validation.local_engine(system, {}, dedicated=DEDICATED)
        == "the dedicated engine endpoint is not a socket"
    )


@pytest.mark.parametrize("index", range(1, 7))
@pytest.mark.parametrize("code", [1, None])
def test_dedicated_metadata_failure(index: int, code: int | None) -> None:
    _, runner, system = dedicated_fixture()
    runner.replacements[index] = Result(code, "private", "private")
    messages = [
        "the Docker context could not be read",
        "the Docker context could not be inspected",
        "the dedicated engine containers could not be listed",
        "the dedicated engine volumes could not be listed",
        "the dedicated engine networks could not be listed",
        "the Docker API version could not be read",
    ]
    assert validation.local_engine(system, {}, dedicated=DEDICATED) == (
        "timed out" if code is None else messages[index - 1]
    )
    assert len(runner.calls) == index


def test_validate_refuses_dedicated_flag() -> None:
    with pytest.raises(SystemExit) as exc:
        cli.parser().parse_args(
            ["o11y", "validate", "--source", "/source", "--dedicated-engine", DEDICATED]
        )
    assert exc.value.code == 2


def test_dedicated_engine_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.parser().parse_args(["o11y", "smoke", "--help"])
    assert exc.value.code == 0
    assert "--dedicated-engine ENDPOINT" in capsys.readouterr().out
