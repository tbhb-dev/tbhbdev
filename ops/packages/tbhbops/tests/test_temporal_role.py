"""Check the Temporal role's start-up order against a fake Docker."""

import stat
import subprocess
from pathlib import Path

import jinja2
import yaml

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
TASKS = ANSIBLE / "roles" / "temporal" / "tasks"
FAKE = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
case "$*" in *schema_version*) exit "${FAKE_SCHEMA_RC:-0}" ;; esac
"""


def _load(name: str) -> list[dict]:
    return yaml.safe_load((TASKS / name).read_text())


def _run_up(tmp_path: Path, schema_rc: int) -> list[str]:
    """Run each up.yml command through a fake docker and return what it logged."""
    docker = tmp_path / "docker"
    docker.write_text(FAKE)
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "log"
    log.touch()
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    variables: dict = {"temporal_root": str(tmp_path)}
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
            env={"FAKE_DOCKER_LOG": str(log), "FAKE_SCHEMA_RC": str(schema_rc)},
        )
        if "register" in task:
            variables[task["register"]] = {"rc": result.returncode}
    return [line.removeprefix("compose ") for line in log.read_text().splitlines()]


PROBE = "exec -T postgres psql -U postgres -d temporal -tAc SELECT 1 FROM schema_version LIMIT 1"
SCHEMA = "run --rm --no-deps schema"
BEFORE_SCHEMA = ["up -d --wait postgres", PROBE]
AFTER_SCHEMA = ["up -d --wait --remove-orphans", "run --rm namespaces"]


def test_a_database_without_a_schema_runs_init_then_update_then_up_then_namespaces(
    tmp_path: Path,
) -> None:
    assert _run_up(tmp_path, schema_rc=1) == [
        *BEFORE_SCHEMA,
        SCHEMA,
        SCHEMA,
        *AFTER_SCHEMA,
    ]


def test_a_database_with_a_schema_skips_init_and_still_updates_before_up(
    tmp_path: Path,
) -> None:
    assert _run_up(tmp_path, schema_rc=0) == [*BEFORE_SCHEMA, SCHEMA, *AFTER_SCHEMA]


def test_check_mode_runs_none_of_the_steps() -> None:
    main = _load("main.yml")
    include = main[-1]
    assert include["ansible.builtin.include_tasks"] == "up.yml"
    assert include["when"] == "not ansible_check_mode"
