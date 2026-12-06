"""Check the Temporal role's start-up order against a fake Docker."""

import json
import shlex
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

import jinja2
import jinja2.nativetypes
import pytest
import yaml

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
TASKS = ANSIBLE / "roles" / "temporal" / "tasks"
FAKE = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
case "$*" in
*"ps --all"*) printf '%s\\n' "$FAKE_PS" ;;
esac
"""
SERVICES = ["temporal", "ui", "ui-tls", "ts"]


def _container(service: str, state: str = "running", health: str = "healthy") -> dict:
    return {"Service": service, "State": state, "Health": health}


def _lines(containers: list[dict]) -> str:
    return "\n".join(json.dumps(container) for container in containers)


HEALTHY = _lines([_container(service) for service in SERVICES])


def _load(name: str) -> list[dict]:
    return yaml.safe_load((TASKS / name).read_text())


@dataclass
class Run:
    commands: list[str]
    failed: bool


def _run_up(tmp_path: Path, ps: str = HEALTHY) -> Run:
    """Run each up.yml command through a fake docker and return what it logged.

    A task fails the role when its command exits non-zero, unless the task
    says otherwise, or when its single `until` attempt is false.
    """
    docker = tmp_path / "docker"
    docker.write_text(FAKE)
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "log"
    log.touch()
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.filters["from_json"] = json.loads
    native = jinja2.nativetypes.NativeEnvironment(undefined=jinja2.StrictUndefined)
    native.filters["from_json"] = json.loads
    variables: dict = {"temporal_root": str(tmp_path)}
    failed = False
    for task in _load("up.yml"):
        if "when" in task and not environment.compile_expression(task["when"])(
            **variables
        ):
            continue
        command = task["ansible.builtin.command"]
        assert command["chdir"] == "{{ temporal_root }}"
        argv = [
            environment.from_string(arg).render(**variables) for arg in command["argv"]
        ]
        argv[0] = str(docker)
        result = subprocess.run(
            argv,
            cwd=tmp_path,
            check=False,
            capture_output=True,
            text=True,
            env={
                "FAKE_DOCKER_LOG": str(log),
                "FAKE_PS": ps,
            },
        )
        if "register" in task:
            variables[task["register"]] = {
                "rc": result.returncode,
                "stdout": result.stdout,
                "stdout_lines": result.stdout.splitlines(),
            }
        for name, expression in task.get("vars", {}).items():
            variables[name] = (
                native.from_string(expression).render(**variables)
                if isinstance(expression, str)
                else expression
            )
        failed = ("failed_when" not in task and result.returncode != 0) or not all(
            environment.compile_expression(condition)(**variables)
            for condition in task.get("until", [])
        )
        if failed:
            break
    commands = [line.removeprefix("compose ") for line in log.read_text().splitlines()]
    return Run(commands, failed)


SCHEMA = "run --rm --no-deps schema"
PS = "ps --all --format json"
HEALTH = (
    "run --rm --no-deps --volume {root}/certs/ui-client:/certs:ro"
    " --entrypoint temporal namespaces operator cluster health"
    " --address temporal:7233 --tls --tls-ca-path /certs/ca.pem"
    " --tls-cert-path /certs/client.pem --tls-key-path /certs/client-key.pem"
    " --tls-server-name temporal"
)
AFTER_SCHEMA = ["up -d --wait --remove-orphans", "run --rm namespaces"]


def _gate(tmp_path: Path) -> list[str]:
    return [PS, HEALTH.format(root=tmp_path)]


def test_the_schema_job_runs_once_then_up_then_namespaces(tmp_path: Path) -> None:
    assert _run_up(tmp_path) == Run(
        [SCHEMA, *AFTER_SCHEMA, *_gate(tmp_path)], failed=False
    )


def test_no_step_starts_or_probes_a_postgres_container(tmp_path: Path) -> None:
    assert not any("postgres" in command for command in _run_up(tmp_path).commands)


def test_a_json_array_of_containers_passes_the_gate(tmp_path: Path) -> None:
    array = json.dumps([_container(service) for service in SERVICES])
    assert _run_up(tmp_path, ps=array).commands[-2:] == _gate(tmp_path)


@pytest.mark.parametrize(
    "broken",
    [
        _container("ui", health="unhealthy"),
        _container("ui", health="starting"),
        _container("ui", state="exited", health=""),
        _container("ui", state="restarting"),
    ],
)
def test_one_container_not_running_and_healthy_fails_before_the_health_command(
    tmp_path: Path, broken: dict
) -> None:
    containers = [_container(s) for s in SERVICES if s != broken["Service"]]
    run = _run_up(tmp_path, ps=_lines([*containers, broken]))
    assert run.failed
    assert run.commands[-1] == PS


def test_a_missing_long_running_container_fails_the_gate(tmp_path: Path) -> None:
    containers = [_container(service) for service in SERVICES[:-1]]
    run = _run_up(tmp_path, ps=_lines(containers))
    assert run.failed
    assert run.commands[-1] == PS


def test_the_gate_runs_after_the_namespace_job(tmp_path: Path) -> None:
    commands = _run_up(tmp_path).commands
    assert commands.index("run --rm namespaces") < commands.index(PS)


def test_check_mode_runs_none_of_the_steps() -> None:
    main = _load("main.yml")
    include = main[-1]
    assert include["ansible.builtin.include_tasks"] == "up.yml"
    assert include["when"] == "not ansible_check_mode"


def test_dedicated_postgres_apply_requires_a_failed_gate_run() -> None:
    play = yaml.safe_load((ANSIBLE / "playbooks" / "temporal.yml").read_text())[0]
    gate = play["pre_tasks"][0]
    assert gate["when"] == "not ansible_check_mode"
    condition = jinja2.Environment().compile_expression(
        gate["ansible.builtin.assert"]["that"][0]
    )
    assert not condition()
    assert not condition(temporal_postgres17_failed_run="0")
    assert condition(temporal_postgres17_failed_run="12345")


def test_the_environment_file_names_the_shared_server_on_port_5432() -> None:
    copy = next(
        task["ansible.builtin.copy"]
        for task in _load("render.yml")
        if "ansible.builtin.copy" in task
        and task["ansible.builtin.copy"]["dest"].endswith("/temporal.env")
    )
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.globals["lookup"] = lambda *_: "fake-password"
    environment.filters["quote"] = shlex.quote
    rendered = environment.from_string(copy["content"]).render(
        temporal_postgres_host="fake-postgres",
        temporal_lookup_command="fake-lookup",
        temporal_app_ref="op://fake-vault/app/password",
    )
    assert "POSTGRES_SEEDS=fake-postgres\n" in rendered
    assert "DB_PORT=5432\n" in rendered
    assert "POSTGRES_SEEDS=postgres\n" not in rendered
