"""Check the Postgres role's input checks, secret handling, start-up order, and playbook."""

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

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "postgres"
REFS = [
    "postgres_password_ref",
    "postgres_pgbouncer_userlist_ref",
    "postgres_exporter_password_ref",
    "postgres_pgbouncer_exporter_password_ref",
]
INPUTS = {
    "postgres_root": "/opt/postgres",
    "postgres_data_dir": "/var/lib/postgres",
    "postgres_log_dir": "/var/log/postgres",
    "postgres_otlp_endpoint": "http://o11y.internal:4318",
    "postgres_overlay_host": "postgres-prod",
    "postgres_secrets_vault": "fake-vault",
    "postgres_lookup_command": "fake-lookup",
    **{name: f"op://fake-vault/{name}/password" for name in REFS},
}
SERVICES = [
    "postgres",
    "pgbouncer",
    "postgres-exporter",
    "pgbouncer-exporter",
    "alloy",
    "ts",
]
FAKE_DOCKER = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
case "$*" in
*"ps --all"*) printf '%s\\n' "$FAKE_PS" ;;
esac
"""


def _tasks(name: str) -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / name).read_text())


def _assertions() -> list[str]:
    task = next(t for t in _tasks("main.yml") if "ansible.builtin.assert" in t)
    return task["ansible.builtin.assert"]["that"]


def _passes(inputs: dict[str, object]) -> bool:
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.tests["match"] = lambda value, pattern: bool(
        isinstance(value, str) and re.match(pattern, value)
    )
    return all(
        environment.compile_expression(expression)(**inputs)
        for expression in _assertions()
    )


def test_the_checks_accept_valid_inputs() -> None:
    assert _passes(INPUTS)


@pytest.mark.parametrize("name", list(INPUTS))
def test_the_checks_fail_when_any_required_input_is_empty(name: str) -> None:
    assert not _passes(INPUTS | {name: ""})


@pytest.mark.parametrize("name", REFS)
@pytest.mark.parametrize(
    "bad",
    [
        "",
        "plain-secret",
        "https://fake-vault/item/field",
        "op://other-vault/item/field",
        "op://fake-vault/item",
        "op://fake-vault/item/field/extra",
    ],
)
def test_the_checks_refuse_a_non_vault_reference(name: str, bad: str) -> None:
    assert not _passes(INPUTS | {name: bad})


@pytest.mark.parametrize(
    "path_var", ["postgres_root", "postgres_data_dir", "postgres_log_dir"]
)
@pytest.mark.parametrize("bad", ["relative/path", "/bad path", "/"])
def test_the_checks_refuse_invalid_paths(path_var: str, bad: str) -> None:
    assert not _passes(INPUTS | {path_var: bad})


def test_the_checks_refuse_an_unnamed_vault() -> None:
    assert not _passes(INPUTS | {"postgres_secrets_vault": "bad/vault"})


def _file_tasks() -> list[dict]:
    return [t for t in _tasks("render.yml") if "ansible.builtin.copy" in t]


def test_every_environment_and_secret_file_has_mode_0600() -> None:
    copies = _file_tasks()
    assert len(copies) == 5
    for task in copies:
        assert task["ansible.builtin.copy"]["mode"] == "0600"


def test_the_secrets_directory_is_closed_to_others() -> None:
    (directory,) = (
        t["ansible.builtin.file"]
        for t in _tasks("render.yml")
        if "ansible.builtin.file" in t
    )
    assert directory["state"] == "directory"
    assert directory["mode"] == "0700"


def test_every_task_that_handles_a_secret_value_sets_no_log() -> None:
    handling = [t for t in _tasks("render.yml") if "lookup(" in str(t)]
    assert len(handling) == 4
    for task in handling:
        assert task["no_log"] is True
        assert task["diff"] is False


def test_the_environment_file_holds_no_secret_and_every_secret_is_looked_up() -> None:
    (env_task,) = (t for t in _file_tasks() if "lookup(" not in str(t))
    assert env_task["ansible.builtin.copy"]["dest"].endswith("/.env")
    looked_up = str([t for t in _tasks("render.yml") if "lookup(" in str(t)])
    for name in REFS:
        assert name in looked_up


def test_rendered_env_file_sets_all_compose_variables() -> None:
    (env_task,) = (t for t in _file_tasks() if "lookup(" not in str(t))
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    rendered = environment.from_string(
        env_task["ansible.builtin.copy"]["content"]
    ).render(**INPUTS)
    lines = rendered.splitlines()
    assert "POSTGRES_DATA_DIR=/var/lib/postgres" in lines
    assert "POSTGRES_LOG_DIR=/var/log/postgres" in lines
    assert "POSTGRES_OTLP_ENDPOINT=http://o11y.internal:4318" in lines
    assert "POSTGRES_OVERLAY_HOST=postgres-prod" in lines


def test_rendered_secret_files_use_lookup_and_expected_destinations() -> None:
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.globals["lookup"] = lambda *_: "fake-secret"
    environment.filters["quote"] = shlex.quote
    environment.filters["urlencode"] = lambda value: str(value)
    dests = set()
    for task in _file_tasks():
        copy = task["ansible.builtin.copy"]
        dest = environment.from_string(copy["dest"]).render(**INPUTS)
        dests.add(dest.removeprefix("/opt/postgres/"))
        if "lookup(" in copy["content"]:
            rendered = environment.from_string(copy["content"]).render(**INPUTS)
            assert "fake-secret" in rendered
    assert dests == {
        ".env",
        ".secrets/postgres_password",
        ".secrets/pgbouncer_userlist",
        ".secrets/postgres-exporter.env",
        ".secrets/pgbouncer-exporter.env",
    }


def test_the_specs_require_every_variable_the_tasks_check() -> None:
    options = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())[
        "argument_specs"
    ]["main"]["options"]
    assert all(option["required"] for option in options.values())
    assert set(INPUTS) == set(options)


def test_playbook_applies_the_role_to_the_postgres_group() -> None:
    plays = yaml.safe_load((ANSIBLE / "playbooks" / "postgres.yml").read_text())
    assert plays[0]["hosts"] == "postgres"
    assert plays[0]["become"] is True
    assert plays[0]["roles"] == ["postgres"]


def test_check_mode_skips_up_tasks() -> None:
    main = _tasks("main.yml")
    include = main[-1]
    assert include["ansible.builtin.include_tasks"] == "up.yml"
    assert include["when"] == "not ansible_check_mode"


@dataclass
class Run:
    commands: list[str]
    failed: bool


def _container(service: str, state: str = "running", health: str = "healthy") -> dict:
    return {"Service": service, "State": state, "Health": health}


def _lines(containers: list[dict]) -> str:
    return "\n".join(json.dumps(container) for container in containers)


def _run_up(tmp_path: Path, ps: str | None = None) -> Run:
    if ps is None:
        ps = _lines([_container(service) for service in SERVICES])
    docker = tmp_path / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "log"
    log.touch()
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.filters["from_json"] = json.loads
    native = jinja2.nativetypes.NativeEnvironment(undefined=jinja2.StrictUndefined)
    native.filters["from_json"] = json.loads
    variables: dict = {"postgres_root": str(tmp_path)}
    failed = False
    for task in _tasks("up.yml"):
        command = task["ansible.builtin.command"]
        assert command["chdir"] == "{{ postgres_root }}"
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
            env={"FAKE_DOCKER_LOG": str(log), "FAKE_PS": ps},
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


def test_up_starts_compose_and_waits_for_all_services(tmp_path: Path) -> None:
    run = _run_up(tmp_path)
    assert not run.failed
    assert run.commands == [
        "up -d --wait --remove-orphans",
        "ps --all --format json",
        "exec -T postgres pg_isready -U postgres -d postgres",
    ]


def test_unhealthy_service_fails_the_gate(tmp_path: Path) -> None:
    containers = [_container(s) for s in SERVICES if s != "pgbouncer"]
    containers.append(_container("pgbouncer", health="unhealthy"))
    run = _run_up(tmp_path, ps=_lines(containers))
    assert run.failed
    assert run.commands[-1] == "ps --all --format json"
