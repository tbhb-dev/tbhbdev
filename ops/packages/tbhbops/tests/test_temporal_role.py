"""Check the Temporal role's start-up order against a fake Docker."""

import json
import re
import shlex
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

import jinja2
import jinja2.nativetypes
import pytest
import yaml
from ansible.plugins.filter.core import to_bool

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
SERVICES = ["temporal", "ui", "ui-tls", "ts", "alloy"]
# The Alloy image defines no health check, so Compose reports a blank Health.
BLANK_HEALTH = {"alloy"}


def _container(service: str, state: str = "running", health: str = "healthy") -> dict:
    return {"Service": service, "State": state, "Health": health}


def _lines(containers: list[dict]) -> str:
    return "\n".join(json.dumps(container) for container in containers)


def _healthy(service: str) -> dict:
    return _container(service, health="" if service in BLANK_HEALTH else "healthy")


HEALTHY = _lines([_healthy(service) for service in SERVICES])


def _load(name: str) -> list[dict]:
    return yaml.safe_load((TASKS / name).read_text())


@dataclass
class Run:
    commands: list[str]
    failed: bool


def _run_up(tmp_path: Path, ps: str = HEALTHY, **inputs: object) -> Run:
    """Run each up.yml command through a fake docker and return what it logged.

    A task fails the role when its command exits non-zero, unless the task
    says otherwise, or when its single `until` attempt is false.
    """
    docker = tmp_path / "docker"
    docker.write_text(FAKE)
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "log"
    log.touch()
    environment = _playbook_environment()
    environment.filters["from_json"] = json.loads
    native = jinja2.nativetypes.NativeEnvironment(undefined=jinja2.StrictUndefined)
    native.filters.update(environment.filters)
    variables: dict = {"temporal_root": str(tmp_path), **inputs}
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
DESCRIBE = (
    "run --rm --no-deps --volume {root}/certs/ui-client:/certs:ro"
    " --entrypoint temporal namespaces operator namespace describe"
    " --namespace workflows --address temporal:7233 --tls"
    " --tls-ca-path /certs/ca.pem --tls-cert-path /certs/client.pem"
    " --tls-key-path /certs/client-key.pem --tls-server-name temporal"
)
AFTER_SCHEMA = ["up -d --wait --remove-orphans", "run --rm namespaces"]


def _gate(tmp_path: Path) -> list[str]:
    return [PS, HEALTH.format(root=tmp_path), DESCRIBE.format(root=tmp_path)]


def test_the_schema_job_runs_once_then_up_then_namespaces(tmp_path: Path) -> None:
    assert _run_up(tmp_path) == Run(
        [SCHEMA, *AFTER_SCHEMA, *_gate(tmp_path)], failed=False
    )


def test_no_step_starts_or_probes_a_postgres_container(tmp_path: Path) -> None:
    assert not any("postgres" in command for command in _run_up(tmp_path).commands)


def test_a_json_array_of_containers_passes_the_gate(tmp_path: Path) -> None:
    array = json.dumps([_healthy(service) for service in SERVICES])
    assert _run_up(tmp_path, ps=array).commands[-3:] == _gate(tmp_path)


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
    containers = [_healthy(s) for s in SERVICES if s != broken["Service"]]
    run = _run_up(tmp_path, ps=_lines([*containers, broken]))
    assert run.failed
    assert run.commands[-1] == PS


def test_a_missing_long_running_container_fails_the_gate(tmp_path: Path) -> None:
    containers = [_healthy(service) for service in SERVICES[:-1]]
    run = _run_up(tmp_path, ps=_lines(containers))
    assert run.failed
    assert run.commands[-1] == PS


def test_running_alloy_with_blank_health_passes_the_gate(tmp_path: Path) -> None:
    assert _run_up(tmp_path).commands[-2] == HEALTH.format(root=tmp_path)


@pytest.mark.parametrize("state", ["exited", "restarting", "created"])
def test_a_stopped_alloy_fails_before_the_health_command(
    tmp_path: Path, state: str
) -> None:
    containers = [_healthy(s) for s in SERVICES if s != "alloy"]
    run = _run_up(tmp_path, ps=_lines([*containers, _container("alloy", state, "")]))
    assert run.failed
    assert run.commands[-1] == PS


def test_a_missing_alloy_fails_before_the_health_command(tmp_path: Path) -> None:
    containers = [_healthy(s) for s in SERVICES if s != "alloy"]
    run = _run_up(tmp_path, ps=_lines(containers))
    assert run.failed
    assert run.commands[-1] == PS


def test_the_gate_runs_after_the_namespace_job(tmp_path: Path) -> None:
    commands = _run_up(tmp_path).commands
    assert commands.index("run --rm namespaces") < commands.index(PS)


def test_the_workflows_namespace_is_described_after_the_cluster_health_check(
    tmp_path: Path,
) -> None:
    commands = _run_up(tmp_path).commands
    assert commands[-1] == DESCRIBE.format(root=tmp_path)
    assert commands[-2] == HEALTH.format(root=tmp_path)


def test_check_mode_runs_none_of_the_steps() -> None:
    main = _load("main.yml")
    include = main[-1]
    assert include["ansible.builtin.include_tasks"] == "up.yml"
    assert include["when"] == "not ansible_check_mode"


def _playbook_environment() -> jinja2.Environment:
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.filters["bool"] = to_bool
    environment.tests["match"] = lambda value, pattern: bool(re.match(pattern, value))
    return environment


def _run_playbook_pre_tasks(
    *, check_mode: bool = False, **inputs: object
) -> dict[str, object]:
    """Evaluate temporal.yml pre_tasks and return the resulting host variables."""
    play = yaml.safe_load((ANSIBLE / "playbooks" / "temporal.yml").read_text())[0]
    environment = _playbook_environment()
    variables: dict[str, object] = {
        "ansible_check_mode": check_mode,
        **inputs,
    }
    for task in play["pre_tasks"]:
        when = task.get("when", [])
        conditions = when if isinstance(when, list) else [when]
        if not all(
            environment.compile_expression(cond)(**variables) for cond in conditions
        ):
            continue
        if "ansible.builtin.assert" in task:
            for expr in task["ansible.builtin.assert"]["that"]:
                if not environment.compile_expression(expr)(**variables):
                    raise AssertionError(
                        task["ansible.builtin.assert"].get("fail_msg", expr)
                    )
        elif "ansible.builtin.set_fact" in task:
            for name, expr in task["ansible.builtin.set_fact"].items():
                variables[name] = (
                    environment.from_string(expr).render(**variables)
                    if isinstance(expr, str)
                    else expr
                )
    return variables


def _render_temporal_env(postgres_host: object) -> str:
    copy = next(
        task["ansible.builtin.copy"]
        for task in _load("render.yml")
        if "ansible.builtin.copy" in task
        and task["ansible.builtin.copy"]["dest"].endswith("/temporal.env")
    )
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.globals["lookup"] = lambda *_: "fake-password"
    environment.filters["quote"] = shlex.quote
    return environment.from_string(copy["content"]).render(
        temporal_postgres_host=postgres_host,
        temporal_lookup_command="fake-lookup",
        temporal_app_ref="op://fake-vault/app/password",
    )


def test_shared_postgres17_apply_accepts_passed_run_without_failure_id() -> None:
    variables = _run_playbook_pre_tasks(
        temporal_postgres_host="shared-pg17.internal",
        temporal_postgres17_passed_run="12345",
    )
    rendered = _render_temporal_env(variables["temporal_postgres_host"])
    assert "POSTGRES_SEEDS=shared-pg17.internal\n" in rendered


def test_default_path_rejects_failure_evidence_alone() -> None:
    with pytest.raises(AssertionError):
        _run_playbook_pre_tasks(
            temporal_postgres_host="shared-pg17.internal",
            temporal_postgres17_failed_run="12345",
        )


@pytest.mark.parametrize(
    "evidence",
    [
        {},
        {"temporal_postgres17_passed_run": "0"},
        {"temporal_postgres17_passed_run": 0},
        {"temporal_postgres17_passed_run": "-1"},
        {"temporal_postgres17_passed_run": ""},
        {"temporal_postgres17_passed_run": None},
        {"temporal_postgres17_passed_run": "pending"},
        {"temporal_postgres17_passed_run": "skipped"},
        {"temporal_postgres17_passed_run": "cancelled"},
        {"temporal_postgres17_passed_run": True},
        {"temporal_postgres17_passed_run": "123abc"},
        {
            "temporal_postgres_backend": "postgres15",
            "temporal_postgres17_passed_run": "12345",
        },
    ],
)
def test_default_path_rejects_missing_or_invalid_evidence(
    evidence: dict[str, object],
) -> None:
    with pytest.raises(AssertionError):
        _run_playbook_pre_tasks(
            temporal_postgres_host="shared-pg17.internal", **evidence
        )


@pytest.mark.parametrize(
    "evidence",
    [
        {
            "temporal_postgres17_passed_run": "12345",
            "temporal_postgres17_failed_run": "67890",
        },
        {
            "temporal_postgres_backend": "postgres16",
            "temporal_postgres17_passed_run": "12345",
            "temporal_postgres17_failed_run": "67890",
            "temporal_dedicated_postgres_host": "dedicated-pg16.internal",
        },
        {
            "temporal_postgres_backend": "postgres16",
            "temporal_postgres17_passed_run": "12345",
            "temporal_dedicated_postgres_host": "dedicated-pg16.internal",
        },
    ],
)
def test_playbook_rejects_contradictory_evidence(evidence: dict[str, object]) -> None:
    with pytest.raises(AssertionError):
        _run_playbook_pre_tasks(
            temporal_postgres_host="shared-pg17.internal", **evidence
        )


def test_explicit_fallback_requires_failed_run_and_dedicated_endpoint() -> None:
    variables = _run_playbook_pre_tasks(
        temporal_postgres_host="shared-pg17.internal",
        temporal_postgres_backend="postgres16",
        temporal_postgres17_failed_run="67890",
        temporal_dedicated_postgres_host="dedicated-pg16.internal",
    )
    rendered = _render_temporal_env(variables["temporal_postgres_host"])
    assert "POSTGRES_SEEDS=dedicated-pg16.internal\n" in rendered
    assert "POSTGRES_SEEDS=shared-pg17.internal\n" not in rendered

    with pytest.raises(AssertionError):
        _run_playbook_pre_tasks(
            temporal_postgres_host="shared-pg17.internal",
            temporal_postgres_backend="postgres16",
            temporal_postgres17_failed_run="67890",
        )

    with pytest.raises(AssertionError):
        _run_playbook_pre_tasks(
            temporal_postgres_host="shared-pg17.internal",
            temporal_postgres_backend="postgres16",
            temporal_dedicated_postgres_host="dedicated-pg16.internal",
        )


def test_check_mode_preserves_selected_endpoint_without_gate_evidence() -> None:
    shared = _run_playbook_pre_tasks(
        check_mode=True,
        temporal_postgres_host="shared-pg17.internal",
    )
    assert "POSTGRES_SEEDS=shared-pg17.internal\n" in _render_temporal_env(
        shared["temporal_postgres_host"]
    )

    dedicated = _run_playbook_pre_tasks(
        check_mode=True,
        temporal_postgres_host="shared-pg17.internal",
        temporal_postgres_backend="postgres16",
        temporal_dedicated_postgres_host="dedicated-pg16.internal",
    )
    assert "POSTGRES_SEEDS=dedicated-pg16.internal\n" in _render_temporal_env(
        dedicated["temporal_postgres_host"]
    )


def test_the_environment_file_names_the_shared_server_on_port_5432() -> None:
    rendered = _render_temporal_env("fake-postgres")
    assert "POSTGRES_SEEDS=fake-postgres\n" in rendered
    assert "DB_PORT=5432\n" in rendered
    assert "POSTGRES_SEEDS=postgres\n" not in rendered


DEFAULT_LIMITS = {
    "schema": "256m",
    "temporal": "2g",
    "namespaces": "256m",
    "ui": "256m",
    "ui-tls": "128m",
    "alloy": "256m",
    "ts": "256m",
}
INPUTS = {
    "temporal_root": "/opt/temporal",
    "temporal_overlay_host": "temporal-prod",
    "temporal_otlp_endpoint": "https://o11y.internal/otlp",
    "temporal_postgres_host": "postgres",
    "temporal_secrets_vault": "fake-vault",
    "temporal_app_ref": "op://fake-vault/app/password",
}


def _env_lines(**inputs: object) -> list[str]:
    copy = next(
        task["ansible.builtin.copy"]
        for task in _load("render.yml")
        if "ansible.builtin.copy" in task
        and task["ansible.builtin.copy"]["dest"].endswith("/.env")
    )
    environment = _playbook_environment().overlay(trim_blocks=True)
    rendered = environment.from_string(copy["content"]).render(
        temporal_docker_socket={"stat": {"gid": 999}}, **inputs
    )
    return rendered.splitlines()


def _services(lines: list[str]) -> dict[str, dict]:
    """Interpolate compose.yaml the way Compose does from the rendered .env."""
    values = dict(line.split("=", 1) for line in lines)

    def value(match: re.Match[str]) -> str:
        return values.get(match[1]) or match[2] or ""

    compose = ANSIBLE.parent / "apps" / "temporal" / "compose.yaml"
    text = re.sub(r"\$\{(\w+)(?::[-?]([^}]*))?\}", value, compose.read_text())
    profiles = values.get("COMPOSE_PROFILES", "").split(",")
    return {
        name: service
        for name, service in yaml.safe_load(text)["services"].items()
        if not service.get("profiles")
        or set(service["profiles"]).intersection(profiles)
    }


def _passes(inputs: dict[str, object]) -> bool:
    environment = _playbook_environment()
    environment.tests["match"] = lambda value, pattern: bool(
        isinstance(value, str) and re.match(pattern, value)
    )
    return all(
        environment.compile_expression(expression)(**inputs)
        for expression in _load("main.yml")[0]["ansible.builtin.assert"]["that"]
    )


def test_limits_from_the_input_cap_every_service() -> None:
    limits = {
        name: {"mem_limit": f"{n}00m", "cpus": f"0.{n}"}
        for n, name in enumerate(DEFAULT_LIMITS, 1)
    }
    services = _services(_env_lines(**INPUTS, temporal_limits=limits))
    assert set(services) == set(limits)
    for name, limit in limits.items():
        assert services[name]["mem_limit"] == limit["mem_limit"]
        assert services[name]["cpus"] == float(limit["cpus"])


def test_no_limit_input_leaves_the_compose_config_unchanged() -> None:
    lines = _env_lines(**INPUTS)
    assert not [line for line in lines if "LIMIT" in line or "CPUS" in line]
    services = _services(lines)
    assert {n: s["mem_limit"] for n, s in services.items()} == DEFAULT_LIMITS
    assert {s["cpus"] for s in services.values()} == {0}


def test_the_environment_label_defaults_to_production_and_reaches_alloy() -> None:
    assert "TEMPORAL_ENVIRONMENT=production" in _env_lines(**INPUTS)
    lines = _env_lines(**INPUTS, temporal_environment="dev")
    assert _services(lines)["alloy"]["environment"]["TEMPORAL_ENVIRONMENT"] == "dev"
    config = (ANSIBLE.parent / "apps" / "temporal" / "alloy.alloy").read_text()
    assert 'sys.env("TEMPORAL_ENVIRONMENT")' in config


def test_the_checks_refuse_bad_limits() -> None:
    assert _passes(INPUTS)
    assert _passes(
        INPUTS | {"temporal_limits": {"temporal": {"mem_limit": "3g", "cpus": 1.5}}}
    )
    assert not _passes(INPUTS | {"temporal_limits": {"unknown": {"mem_limit": "1g"}}})
    assert not _passes(
        INPUTS | {"temporal_limits": {"temporal": {"mem_limit": "lots"}}}
    )
    assert not _passes(INPUTS | {"temporal_limits": {"temporal": {"cpus": "all"}}})
    assert not _passes(INPUTS | {"temporal_environment": "a b"})


@pytest.mark.parametrize("enabled", [True, False])
def test_tailscale_profile_controls_the_running_services(
    tmp_path: Path, enabled: bool
) -> None:
    inputs: dict[str, object] = dict(INPUTS)
    if not enabled:
        inputs["temporal_tailscale_enabled"] = False
        del inputs["temporal_overlay_host"]
    assert _passes(inputs)
    services = _services(_env_lines(**inputs))
    assert set(services) - {"schema", "namespaces"} == set(SERVICES) - (
        set() if enabled else {"ts"}
    )
    ps = _lines([_healthy(s) for s in services if s in SERVICES])
    role_vars = {} if enabled else {"temporal_tailscale_enabled": False}
    run = _run_up(tmp_path, ps, **role_vars)
    assert not run.failed
    if not enabled:
        assert run.commands.index("--profile tailscale rm --stop --force ts") < (
            run.commands.index("up -d --wait --remove-orphans")
        )
