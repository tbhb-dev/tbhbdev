"""Failure, timeout, model, and cleanup tests for `o11y validate`."""

import argparse
import io
import json
import os
from dataclasses import replace
from pathlib import Path
from typing import override

import pytest
from tbhbops.o11y import validate as model_validate
from tbhbops_cli import cli
from tbhbops_cli.common import CliError
from tbhbops_cli.o11y import render as command
from tbhbops_cli.o11y import validate as validation
from tbhbops_cli.o11y.runner import Result
from tbhbops_cli.testing.o11y_fixture import SOURCE, Fake, world
from tbhbops_cli.testing.o11y_validate_fixture import (
    STABILITY_LOG,
    ValidationRunner,
    validate_run,
    validation_fixture,
)


@pytest.mark.parametrize("index", range(1, 18))
def test_validate_every_timeout(index: int) -> None:
    fs = validation_fixture()
    runner = ValidationRunner({index: Result(None)})
    code, out, err = validate_run(fs, runner)
    assert code == 1
    assert err == ""
    part = next(
        part
        for first, last, part in (
            (1, 4, "local engine"),
            (5, 7, "compose model"),
            (8, 9, "loki"),
            (10, 11, "tempo"),
            (12, 13, "mimir"),
            (14, 17, "alloy"),
        )
        if first <= index <= last
    )
    assert f"FAIL {part}: timed out\n" in out
    assert not any(
        Path("/temporary") == p or Path("/temporary") in p.parents for p in fs.modes
    )


@pytest.mark.parametrize(
    ("index", "message"),
    [
        (1, "the Docker context could not be read"),
        (2, "the Docker context could not be inspected"),
        (3, "the engine is not this machine's own"),
        (4, "the Docker API version could not be read"),
        (5, "compose.yaml does not load"),
        (6, "compose.tools.yaml does not load"),
        (7, "could not read model"),
        (8, "the real config was rejected"),
        (9, "the invalid fixture failed without naming what is broken in it"),
        (10, "the real config was rejected"),
        (11, "the invalid fixture failed without naming what is broken in it"),
        (12, "the real config was rejected"),
        (13, "the invalid fixture failed without naming what is broken in it"),
        (14, "the real config was rejected"),
        (15, "the invalid fixture failed without naming what is broken in it"),
        (16, "config.alloy is not formatted"),
    ],
)
def test_validate_failures(index: int, message: str) -> None:
    # Calls 16 and 17 are stability and formatting; valid/invalid checks start at 8.
    if index == 16:
        index = 17
    code, out, err = validate_run(
        validation_fixture(), ValidationRunner({index: Result(1)})
    )
    assert code == 1
    assert err == ""
    part = next(
        part
        for first, last, part in (
            (1, 4, "local engine"),
            (5, 7, "compose model"),
            (8, 9, "loki"),
            (10, 11, "tempo"),
            (12, 13, "mimir"),
            (14, 17, "alloy"),
        )
        if first <= index <= last
    )
    assert f"FAIL {part}: {message}\n" in out


@pytest.mark.parametrize(
    "result",
    [
        Result(0, "bad"),
        Result(0, "{}"),
        Result(0, '{"services":{"alloy":{"command":[]}}}'),
        Result(
            0,
            (
                '{"services":{"alloy":{"command":'
                '["--stability.level=experimental"],"image":3}}}'
            ),
        ),
    ],
)
def test_validate_bad_model(result: Result) -> None:
    code, out, err = validate_run(validation_fixture(), ValidationRunner({7: result}))
    assert code == 1
    assert err == ""
    assert "FAIL compose model: missing images or Alloy --stability.level\n" in out


def test_validate_static_and_render_failures() -> None:
    fs = validation_fixture()
    fs.files[SOURCE / "compose.yaml"] = "bad: ["
    runner = ValidationRunner()
    code, out, err = validate_run(fs, runner)
    assert (code, err) == (1, "")
    assert out == "FAIL static: configuration tree could not be read or parsed\n"
    assert runner.calls == []
    fs = validation_fixture()
    fs.files[SOURCE / "config/alloy/config.alloy"] = ""
    code, out, err = validate_run(fs, ValidationRunner())
    assert (code, err) == (1, "")
    assert out.startswith("FAIL static: a scrape lacks")
    fs = Fake()
    code, out, err = validate_run(fs, ValidationRunner())
    assert (code, out, err) == (
        1,
        "FAIL validate: RenderRelease release failed: CliError\n",
        "",
    )


def test_model_image_type_checked() -> None:
    model_data: model_validate.Document = {
        "services": {
            name: {
                "image": name + ":pinned",
                "command": ["run", "--stability.level=experimental"],
            }
            for name in ("alloy", "tempo", "mimir", "loki")
        }
    }
    model_data["services"]["tempo"]["image"] = False
    code, out, err = validate_run(
        validation_fixture(), ValidationRunner({7: Result(0, json.dumps(model_data))})
    )
    assert (code, err) == (1, "")
    assert out.endswith(
        "FAIL compose model: missing images or Alloy --stability.level\n"
    )


def test_fixture_and_stability_stderr() -> None:
    runner = ValidationRunner(
        {
            9: Result(1, "", "field not_a_loki_section not found"),
            16: Result(1, "", STABILITY_LOG),
        }
    )
    assert validate_run(validation_fixture(), runner)[0] == 0
    code, out, err = validate_run(
        validation_fixture(), ValidationRunner({16: Result(0)})
    )
    assert (code, err) == (1, "")
    assert (
        "FAIL alloy: config.alloy passes at the default stability level, "
        "so --stability.level=experimental is not needed\n"
    ) in out


def test_checks_return_boolean_failure() -> None:
    fs = validation_fixture()
    runner = ValidationRunner({5: Result(1)})
    system = replace(world(fs), runner=runner, platform="darwin")
    configs = {
        name: Path("/config") / name for name in ("alloy", "loki", "mimir", "tempo")
    }
    assert (
        validation._checks(  # boolean contract used by dispatch
            system, {}, Path("/release"), configs, Path("/invalid"), io.StringIO()
        )
        is False
    )


def test_validate_temporary_failure() -> None:
    class Denied(Fake):
        @override
        def temporary_directory(self) -> Path:
            raise PermissionError

    assert validate_run(Denied(), ValidationRunner()) == (
        1,
        "FAIL validate: CreateTemporary directory failed: PermissionError\n",
        "",
    )


def test_validate_nested_dashboard() -> None:
    fs = validation_fixture()
    path = SOURCE / "config/grafana/dashboards/nested"
    fs.mkdir(path)
    fs.write_atomic(
        path / "bad.json",
        ('{"uid":"bad","title":"Bad","variables":[{"datasource":{"uid":"unknown"}}]}'),
        0o644,
    )
    code, out, err = validate_run(fs, ValidationRunner())
    assert (code, out, err) == (
        1,
        "FAIL static: nested/bad.json: datasource uid unknown does not exist\n",
        "",
    )


@pytest.mark.parametrize("failed", [False, True])
@pytest.mark.parametrize(
    "exception", [PermissionError, ValueError, CliError, RuntimeError]
)
def test_validate_cleanup_failure_preserves_result(
    failed: bool, exception: type[Exception], monkeypatch: pytest.MonkeyPatch
) -> None:
    fs = validation_fixture()

    def fail(path: Path) -> os.stat_result | None:
        assert path == Path("/temporary")
        message = "sensitive exception text"
        raise exception(message)

    original = command.dispatch

    # Only fail the root lookup, leaving static reads and fixture writes intact.
    original_lstat = fs.lstat

    def deny_root(path: Path) -> os.stat_result | None:
        if path == Path("/temporary"):
            return fail(path)
        return original_lstat(path)

    def render_then_deny(args: argparse.Namespace, system: cli.System) -> None:
        original(args, system)
        monkeypatch.setattr(fs, "lstat", deny_root)

    monkeypatch.setattr(command, "dispatch", render_then_deny)
    if failed:
        fs.files[SOURCE / "config/alloy/config.alloy"] = ""
    code, out, err = validate_run(fs, ValidationRunner())
    assert (code, err) == (1, "")
    assert out.endswith(
        "FAIL validate: temporary directory '/temporary' could not be removed\n"
    )
    assert out.count("could not be removed") == 1
    assert out.startswith("FAIL static:" if failed else "ok static:")


@pytest.mark.parametrize(
    ("step", "item", "attribute"),
    [
        ("RenderRelease", "release", "dispatch"),
        ("ReadEnvironment", "release/.env", "read_text"),
        ("ReadConfigs", "release/.env", "Path"),
        ("PrepareFixtures", "invalid", "_fixtures"),
        ("RunChecks", "docker", "_checks"),
    ],
)
def test_validate_failed_steps(
    step: str, item: str, attribute: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    fs = validation_fixture()

    def fail(*_args: object, **_kwargs: object) -> None:
        message = "sensitive exception text"
        raise ValueError(message)

    if attribute == "dispatch":
        monkeypatch.setattr(command, attribute, fail)
    elif attribute == "read_text":
        original = command.dispatch

        def render_then_deny(args: argparse.Namespace, system: cli.System) -> None:
            original(args, system)
            fs.denied.add(Path("/temporary/release/.env"))

        monkeypatch.setattr(command, "dispatch", render_then_deny)
    else:
        monkeypatch.setattr(validation, attribute, fail)
    code, out, err = validate_run(fs, ValidationRunner())
    exception = "PermissionError" if attribute == "read_text" else "ValueError"
    assert (code, err) == (1, "")
    assert out.endswith(f"FAIL validate: {step} {item} failed: {exception}\n")
    assert "sensitive" not in out
    assert Path("/temporary") not in fs.modes


@pytest.mark.parametrize("index", [8, 17])
@pytest.mark.parametrize("exit_code", [124, 125, 126, 127, 137, -9])
def test_real_config_launch_failure(index: int, exit_code: int) -> None:
    code, out, err = validate_run(
        validation_fixture(), ValidationRunner({index: Result(exit_code)})
    )
    assert (code, err) == (1, "")
    if exit_code < 0:
        message = "the real config check was killed by a signal"
    elif exit_code >= 125:
        message = f"the real config check never started (exit {exit_code})"
    else:
        message = (
            "the real config was rejected"
            if index == 8
            else "config.alloy is not formatted"
        )
    part = "loki" if index == 8 else "alloy"
    assert f"FAIL {part}: {message}\n" in out
