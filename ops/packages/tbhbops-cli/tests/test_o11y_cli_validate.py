"""Tests for the `o11y validate` command and validator execution contracts."""

import argparse
import io
import json
import shutil
import stat
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, override

import pytest
from tbhbops.o11y import validate as model_validate
from tbhbops_cli import cli
from tbhbops_cli.o11y import filesystem
from tbhbops_cli.o11y import render as command
from tbhbops_cli.o11y import validate as validation
from tbhbops_cli.o11y.runner import Result, SubprocessRunner
from tbhbops_cli.testing.o11y_fixture import SOURCE, Fake, world

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


def validation_panels(names: tuple[str, ...]) -> list[model_validate.Document]:
    memory = [
        {"expr": f'process_resident_memory_bytes{{job="o11y/{name}"}} / 805306368'}
        for name in names
        if name != "rustfs"
    ]
    memory.append(
        {
            "expr": (
                "max(rustfs_system_process_resident_memory_bytes"
                '{job="o11y/rustfs"}) / 805306368'
            )
        }
    )
    samples = [
        {"expr": (f'scrape_samples_post_metric_relabeling{{job="o11y/{name}"}} / 3000')}
        for name in names
        if name != "rustfs"
    ]
    return [
        {
            "id": 1,
            "title": "Resident memory against mem_limit",
            "datasource": {"uid": "mimir"},
            "targets": memory,
        },
        {
            "id": 2,
            "title": "Scraped samples against sample_limit",
            "datasource": {"uid": "mimir"},
            "targets": samples,
        },
    ]


def validation_fixture() -> Fake:
    fs = Fake()
    scrapes = ""
    services: dict[str, model_validate.Document] = {}
    for name in ("alloy", "grafana", "loki", "mimir", "rustfs", "tempo"):
        services[name] = {"image": f"{name}:pinned", "mem_limit": "768m"}
    services["alloy"].update(
        environment={"GOMEMLIMIT": "600MiB"},
        stop_grace_period="30s",
        command=["run", "--stability.level=experimental"],
        ports=["127.0.0.1:4317:4317"],
    )
    services["grafana"].update(
        environment={"GF_SMTP_PASSWORD__FILE": "/run/o11y/alert_smtp_password"},
        volumes=[
            f"${{O11Y_DATA_DIR:?}}/secrets/{name}:/run/o11y/{name}:ro"
            for name in ("alert_discord_webhook_url", "alert_smtp_password")
        ],
    )
    panels = validation_panels(tuple(services))
    for name in services:
        if name != "rustfs":
            scrapes += (
                f'prometheus.scrape "{name}" {{\n'
                f' targets = [{{"job" = "o11y/{name}"}}]\n'
                " sample_limit = 3000\n label_limit = 40\n"
                ' body_size_limit = "16MiB"\n}\n'
            )
    alloy = (
        scrapes
        + """prometheus.remote_write "mimir" {
 endpoint {
   queue_config {
    capacity = 5000
   }
 }
 wal {}
}
otelcol.receiver.otlp "self" {
 http {}
}
otelcol.exporter.otlphttp "mimir_self" {
 sending_queue {
  sizer = "items"
  queue_size = 12000
 }
}
"""
    )
    content = {
        "compose.yaml": json.dumps({"services": services}),
        "compose.tools.yaml": '{"services":{}}',
        "config/alloy/config.alloy": alloy,
        "config/grafana/dashboards/general/stack-health.json": json.dumps(
            {"uid": "health", "title": "Health", "panels": panels}
        ),
        (
            "config/grafana/provisioning/datasources/datasources.yaml"
        ): '{"datasources":[{"uid":"mimir"}]}',
        "config/grafana/provisioning/alerting/alerting.yaml": (
            "url: $__file{/run/o11y/alert_discord_webhook_url}"
        ),
        "config/grafana/provisioning/alerting/rules.yaml": (
            "rustfs_system_process_resident_memory_bytes"
            '{job="o11y/rustfs"}) / 805306368\n'
        ),
        **{
            f"config/{name}/config.yaml": "valid" for name in ("loki", "tempo", "mimir")
        },
    }
    for name, text in content.items():
        path = SOURCE / name
        for parent in reversed(path.parents):
            if parent not in fs.modes:
                fs.mkdir(parent)
        fs.write_atomic(path, text, 0o644)
    fs.modes[Path("/var/run/docker.sock")] = stat.S_IFSOCK | 0o600
    return fs


STABILITY_LOG = (
    "Error: /etc/alloy/config.alloy:1:1: component "
    '"otelcol.processor.deltatocumulative" is at stability '
    'level "experimental", which is below the minimum '
    'allowed stability level "generally-available". Use '
    "--stability.level command-line flag to enable "
    '"experimental" features\nError: validation failed\n'
)


@dataclass
class ValidationRunner(SubprocessRunner):
    replacements: dict[int, Result] = field(default_factory=dict)
    calls: list[tuple[list[str], dict[str, str], int]] = field(default_factory=list)

    @override
    def run(  # one canned response per Docker operation
        self,
        argv: Sequence[str],
        env: Mapping[str, str],
        timeout: int,
        *,
        input_data: str | None = None,
    ) -> Result:
        assert input_data is None
        self.calls.append((list(argv), dict(env), timeout))
        index = len(self.calls)
        if index in self.replacements:
            return self.replacements[index]
        if argv[1:3] == ["context", "show"]:
            return Result(0, "default\n")
        if argv[1:3] == ["context", "inspect"]:
            return Result(0, "unix:///var/run/docker.sock\n")
        if argv[1] == "info":
            return Result(0, "docker-desktop|Docker Desktop\n")
        if argv[1] == "version":
            return Result(0, "1.44\n")
        if argv[-2:] == ["--format", "json"]:
            return Result(
                0,
                json.dumps(
                    {
                        "services": {
                            name: {
                                "image": name + ":pinned",
                                "command": ["run", "--stability.level=experimental"],
                            }
                            for name in ("loki", "tempo", "mimir", "alloy")
                        }
                    }
                ),
            )
        if argv[-2:] == ["validate", "/etc/alloy/config.alloy"]:
            return Result(1, STABILITY_LOG)
        if argv[-1].startswith("/invalid/") or any(
            arg.startswith("-config.file=/invalid/") for arg in argv
        ):
            return Result(
                1,
                (
                    "field not_a_loki_section not found\nfield "
                    "not_a_tempo_section not found\nfield "
                    "not_a_mimir_section not found\ncomponent "
                    '"otelcol.exporter.otlp.missing.input" does not exist'
                ),
            )
        return Result(0)


def validate_run(
    fs: Fake, runner: ValidationRunner, env: dict[str, str] | None = None
) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    system = replace(
        world(fs),
        runner=runner,
        platform="darwin",
        env=env or {"HOME": "/operator", "PATH": "/bin"},
    )
    code = cli.run(["o11y", "validate", "--source", str(SOURCE)], system, out, err)
    return code, out.getvalue(), err.getvalue()


def test_validate_success_and_isolation() -> None:
    fs = validation_fixture()
    runner = ValidationRunner()
    code, out, err = validate_run(
        fs,
        runner,
        {
            "PATH": "/bin",
            "HOME": "/operator",
            "O11Y_DATA_DIR": "sentinel",
            "COMPOSE_FILE": "sentinel",
            "O11Y_COMPOSE": "sentinel",
            "DOCKER_HOST": "sentinel",
            "DOCKER_API_VERSION": "sentinel",
        },
    )
    assert (code, err) == (0, "")
    assert out == (
        (
            "ok static: configuration checks pass\nok local engine: "
            "verified\nok compose model: compose.yaml loads\nok "
            "compose model: compose.tools.yaml loads\n"
        )
        + "".join(
            f"ok {name}: valid accepted, invalid rejected\n"
            for name in ("loki", "tempo", "mimir", "alloy")
        )
        + (
            "ok alloy: otelcol.processor.deltatocumulative is the "
            "only component below generally available\nok alloy: "
            "formatted\n"
        )
    )
    assert not any(
        Path("/temporary") == p or Path("/temporary") in p.parents for p in fs.modes
    )
    assert len(runner.calls) == 17
    for index, (argv, env, timeout) in enumerate(runner.calls):
        assert env == {"PATH": "/bin", "HOME": "/operator"} | (
            {"DOCKER_API_VERSION": "1.44"} if index >= 4 else {}
        )
        if argv[1] == "run":
            assert argv[2:10] == [
                "--rm",
                "--network",
                "none",
                "-e",
                "AWS_ACCESS_KEY_ID=validate",
                "-e",
                "AWS_SECRET_ACCESS_KEY=validate",
                "-v",
            ]
            assert argv[11:13] == ["-v", "/temporary/invalid:/invalid:ro"]
            assert argv[10].startswith("/temporary/config/")
            assert argv[10].endswith(":ro")
            assert timeout == 900
        elif argv[1] == "compose":
            assert argv[2:5] == ["--env-file", "/temporary/release/.env.validate", "-f"]
            assert timeout == 120
        else:
            assert timeout == 60
    writes = [
        c
        for c in fs.calls
        if c[0] == "write"
        and isinstance(c[1], Path)
        and c[1].parent == Path("/temporary/invalid")
    ]
    assert len(writes) == 4
    assert all(c[2] == 0o644 for c in writes)
    assert ("chmod", Path("/temporary/invalid"), 0o755) in fs.calls
    assert {entry[1].name for entry in writes if isinstance(entry[1], Path)} == {
        "config.alloy",
        "loki.yaml",
        "tempo.yaml",
        "mimir.yaml",
    }
    assert [argv[5:] for argv, _, _ in runner.calls if argv[1] == "compose"] == [
        ["/temporary/release/compose.yaml", "config", "-q"],
        ["/temporary/release/compose.tools.yaml", "config", "-q"],
        ["/temporary/release/compose.yaml", "config", "--format", "json"],
    ]
    assert runner.calls[13][0][-3:] == [
        "validate",
        "--stability.level=experimental",
        "/etc/alloy/config.alloy",
    ]
    assert runner.calls[14][0][-3:] == [
        "validate",
        "--stability.level=experimental",
        "/invalid/config.alloy",
    ]
    assert runner.calls[-1][0][-3:] == ["fmt", "--test", "/etc/alloy/config.alloy"]


@pytest.mark.parametrize(
    ("component", "valid", "invalid"),
    [
        (
            "loki",
            [
                "-config.file=/etc/loki/config.yaml",
                "-config.expand-env=true",
                "-verify-config",
            ],
            [
                "-config.file=/invalid/loki.yaml",
                "-config.expand-env=true",
                "-verify-config",
            ],
        ),
        (
            "tempo",
            [
                "-target=all",
                "-config.file=/etc/tempo/config.yaml",
                "-config.verify=true",
            ],
            ["-target=all", "-config.file=/invalid/tempo.yaml", "-config.verify=true"],
        ),
        (
            "mimir",
            [
                "-config.file=/etc/mimir/config.yaml",
                "-config.expand-env=true",
                "-modules",
            ],
            ["-config.file=/invalid/mimir.yaml", "-config.expand-env=true", "-modules"],
        ),
        (
            "alloy",
            ["validate", "--stability.level=experimental", "/etc/alloy/config.alloy"],
            ["validate", "--stability.level=experimental", "/invalid/config.alloy"],
        ),
    ],
)
def test_validator_arguments(
    component: str, valid: list[str], invalid: list[str]
) -> None:
    assert (
        validation.validator_arguments(
            component, "--stability.level=experimental", fixture=False
        )
        == valid
    )
    assert (
        validation.validator_arguments(
            component, "--stability.level=experimental", fixture=True
        )
        == invalid
    )


def test_image_runner_exact_contract() -> None:
    runner = ValidationRunner()
    env = {"PATH": "/bin", "HOME": "/operator"}
    system = replace(world(Fake()), runner=runner)
    image = validation.Images(
        system,
        env,
        {"loki": Path("/config/loki")},
        Path("/invalid"),
        {"loki": {"image": "loki:pinned"}},
    )
    assert image.run("loki", ["-verify-config"]) == Result(0)
    assert runner.calls == [
        (
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "-e",
                "AWS_ACCESS_KEY_ID=validate",
                "-e",
                "AWS_SECRET_ACCESS_KEY=validate",
                "-v",
                "/config/loki:/etc/loki:ro",
                "-v",
                "/invalid:/invalid:ro",
                "loki:pinned",
                "-verify-config",
            ],
            env,
            900,
        )
    ]


def test_validate_usage_and_parser(capsys: pytest.CaptureFixture[str]) -> None:
    for args in ((), ("--source",), ("--source", "/source", "--model")):
        with pytest.raises(SystemExit) as exc:
            cli.parser().parse_args(["o11y", "validate", *args])
        assert exc.value.code == 2
    capsys.readouterr()
    with pytest.raises(SystemExit) as exc:
        cli.parser().parse_args(["o11y", "validate", "--help"])
    assert exc.value.code == 0
    help_text = capsys.readouterr().out
    assert "--source SOURCE" in help_text
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["o11y", "--help"])
    assert (
        "validate            check an observability release" in capsys.readouterr().out
    )
    parsed = cli.parser().parse_args(["o11y", "validate", "--source", "relative"])
    assert parsed.group == "o11y"
    assert parsed.command == "validate"
    assert parsed.source == Path("relative")


def test_validate_preserves_explicit_placeholders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = command.dispatch
    observations = []

    def render_capture(args: argparse.Namespace, system: cli.System) -> None:
        observations.append((args, system.env))
        original(args, system)
        env = system.filesystem.read_text(Path("/temporary/release/.env.validate"))
        assert "O11Y_S3_ENV_FILE=dummy-s3.env\n" in env
        assert "O11Y_DATA_DIR=/temporary/data\n" in env
        assert "O11Y_HOST_NAME=validate\n" in env

    monkeypatch.setattr(command, "dispatch", render_capture)
    assert validate_run(validation_fixture(), ValidationRunner())[0] == 0
    assert observations == [
        (
            argparse.Namespace(source=SOURCE, out=Path("/temporary"), config_root=None),
            {
                "O11Y_DATA_DIR": "/temporary/data",
                "O11Y_GRAFANA_ROOT_URL": "https://grafana.example.example.invalid/",
                "O11Y_GRAFANA_OWNER_LOGIN": "owner@example.invalid",
                "O11Y_HOST_NAME": "validate",
            },
        )
    ]


def test_validate_equal_sign_in_temporary_path() -> None:
    class EqualPath(Fake):
        @override
        def temporary_directory(self) -> Path:
            path = Path("/temporary=check")
            self.mkdir(path)
            return path

    fs = validation_fixture()
    other = EqualPath(files=fs.files, modes=fs.modes)
    assert validate_run(other, ValidationRunner())[0] == 0
    assert not any(Path("/temporary=check") in p.parents for p in other.modes)


def test_validate_release_loads_in_compose(tmp_path: Path) -> None:
    system = cli.real_system()
    system = replace(
        system,
        env=dict(system.env) | {"REGISTRY_CACHE_HOST": "registry.example.invalid"},
    )
    env = model_validate.docker_environment(system.env)
    if system.runner.run(["docker", "compose", "version"], env, 10).code != 0:
        pytest.skip("Docker Compose is unavailable")
    source = next(
        parent / "o11y"
        for parent in Path(__file__).parents
        if (parent / "o11y/compose.yaml").is_file()
    )
    tree = shutil.copytree(source, tmp_path / "source")
    release = validation.prepare(system, tree, tmp_path, "https://example.invalid/")
    argv = ["docker", "compose", "--env-file", str(release / ".env.validate"), "-f"]
    for name in ("compose.yaml", "compose.tools.yaml"):
        result = system.runner.run(
            [*argv, str(release / name), "config", "-q"], env, 30
        )
        assert result.code == 0, result.stderr


def test_validate_real_filesystem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path.resolve()
    source = root / "source"
    repo = next(
        parent
        for parent in Path(__file__).parents
        if (parent / "o11y/compose.yaml").is_file()
    )
    shutil.copytree(repo / "o11y", source)
    target = root / "target"
    target.mkdir()
    link = root / "tmp"
    link.symlink_to(target, target_is_directory=True)
    monkeypatch.setattr(tempfile, "tempdir", str(link))

    @dataclass
    class Runner(SubprocessRunner):
        calls: list[list[str]] = field(default_factory=list)

        @override
        def run(
            self,
            argv: Sequence[str],
            env: Mapping[str, str],
            timeout: int,
            *,
            input_data: str | None = None,
        ) -> Result:
            assert input_data is None
            self.calls.append(list(argv))
            assert timeout == validation.METADATA_TIMEOUT
            assert env["TMPDIR"] == str(link)
            temporary = next(target.iterdir())
            assert temporary == temporary.resolve()
            release = temporary / "release"
            assert (release / ".env").is_file()
            assert (release / ".env.validate").is_file()
            assert (release / "dummy-s3.env").is_file()
            assert (release / "compose.yaml").is_file()
            assert (release / "compose.tools.yaml").is_file()
            for component in validation.COMPONENTS:
                name = "config.alloy" if component == "alloy" else f"{component}.yaml"
                assert (temporary / "invalid" / name).read_bytes() == (
                    Path(validation.__file__).parent / "invalid" / name
                ).read_bytes()
            return Result(0)

    runner = Runner()
    system = replace(
        cli.real_system(),
        filesystem=filesystem.LocalFilesystem(),
        runner=runner,
        cwd=root,
        env={"TMPDIR": str(link)},
    )
    out, err = io.StringIO(), io.StringIO()
    code = cli.run(["o11y", "validate", "--source", str(source)], system, out, err)
    assert (code, err.getvalue()) == (1, "")
    assert out.getvalue() == (
        "ok static: configuration checks pass\n"
        "FAIL local engine: the Docker context does not use "
        "this machine's own daemon socket\n"
    )
    assert runner.calls == [
        ["docker", "context", "show"],
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}", ""],
    ]
    assert list(target.iterdir()) == []
