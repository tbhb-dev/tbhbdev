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
from ansible.plugins.filter.core import to_bool

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "postgres"
REFS = [
    "postgres_password_ref",
    "postgres_pgbouncer_userlist_ref",
    "postgres_pgbouncer_exporter_password_ref",
    "postgres_ts_authkey_ref",
]
PROVISIONED = [
    "temporal",
    "factory_owner",
    "factory_app",
    "factory_ro",
    "gateway_owner",
    "gateway_app",
    "gateway_ro",
    "graph_owner",
    "graph_app",
    "graph_ro",
    "exporter_postgres",
    "pgbouncer_auth",
]
INPUTS = {
    "registry_cache_host": "registry.example.invalid",
    "postgres_root": "/opt/postgres",
    "postgres_storage": "host",
    "postgres_data_dir": "/var/lib/postgres",
    "postgres_log_dir": "/var/log/postgres",
    "postgres_overlay_host": "postgres-prod",
    "postgres_secrets_vault": "fake-vault",
    "postgres_lookup_command": "fake-lookup",
    **{name: f"op://fake-vault/{name}/password" for name in REFS},
    "postgres_role_password_refs": {
        role: f"op://fake-vault/{role}/password" for role in PROVISIONED
    },
}
DOCKER_INPUTS = {
    name: value
    for name, value in INPUTS.items()
    if name not in {"postgres_data_dir", "postgres_log_dir"}
} | {"postgres_storage": "docker"}
DOCKER_VOLUME_NAMES = {
    "postgres_data_volume": "postgres-data-19",
    "postgres_log_volume": "postgres-logs-19",
}
SERVICES = [
    "postgres",
    "pgbouncer",
    "postgres-exporter",
    "pgbouncer-exporter",
    "ts",
]
FAKE_DOCKER = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
case "$*" in
*"ps --all"*) printf '%s\\n' "$FAKE_PS" ;;
"image inspect"*) [ -z "$FAKE_NO_IMAGE" ] || exit 1 ;;
"network inspect"*) case " $FAKE_NETWORKS " in *" $3 "*) ;; *) exit 1 ;; esac ;;
esac
"""
FAKE_BUILD = """#!/bin/sh
printf 'build.sh %s\\n' "$*" >> "$FAKE_DOCKER_LOG"
"""
PROJECT_FILES = ["compose.yaml", "pgbackrest.conf", "provision.sql", "serve.json"]
BUILD_FILES = ["build.sh", "Dockerfile"]
IMAGE = "shared-postgres:19"
NETWORKS = ["backup", "temporal"]
APP = ANSIBLE.parent / "apps" / "postgres"


def _tasks(name: str) -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / name).read_text())


def _assertions() -> list[str]:
    task = next(t for t in _tasks("main.yml") if "ansible.builtin.assert" in t)
    return task["ansible.builtin.assert"]["that"]


def _environment() -> jinja2.Environment:
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.filters["bool"] = to_bool
    environment.filters["to_json"] = json.dumps
    environment.tests["match"] = lambda value, pattern: bool(
        isinstance(value, str) and re.match(pattern, value)
    )
    return environment


def _passes(inputs: dict[str, object]) -> bool:
    environment = _environment()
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


def test_docker_volumes_need_no_host_directory() -> None:
    assert _passes(DOCKER_INPUTS | DOCKER_VOLUME_NAMES)
    assert not _passes(INPUTS | {"postgres_storage": "nfs"})
    assert not _passes(
        DOCKER_INPUTS | DOCKER_VOLUME_NAMES | {"postgres_root": "relative"}
    )


@pytest.mark.parametrize("name", DOCKER_VOLUME_NAMES)
def test_docker_storage_requires_each_volume_name(name: str) -> None:
    inputs = DOCKER_INPUTS | DOCKER_VOLUME_NAMES
    del inputs[name]
    assert not _passes(inputs)
    assert not _passes(inputs | {name: ""})
    assert not _passes(inputs | {name: "./directory"})


@pytest.mark.parametrize("role", PROVISIONED)
def test_the_checks_refuse_a_missing_or_foreign_role_reference(role: str) -> None:
    refs = INPUTS["postgres_role_password_refs"]
    assert not _passes(
        INPUTS | {"postgres_role_password_refs": refs | {role: "plain-secret"}}
    )
    assert not _passes(
        INPUTS
        | {"postgres_role_password_refs": {k: v for k, v in refs.items() if k != role}}
    )


def test_the_checks_refuse_an_unnamed_vault() -> None:
    assert not _passes(INPUTS | {"postgres_secrets_vault": "bad/vault"})


def _file_tasks() -> list[dict]:
    return [
        t
        for t in _tasks("render.yml")
        if "content" in t.get("ansible.builtin.copy", {})
    ]


def test_render_copies_the_project_files_before_compose_runs() -> None:
    (task,) = (
        t
        for t in _tasks("render.yml")
        if "src" in t.get("ansible.builtin.copy", {}) and "loop" in t
    )
    copy = task["ansible.builtin.copy"]
    assert task["loop"] == [
        "compose.yaml",
        "pgbackrest.conf",
        "provision.sql",
        "serve.json",
    ]
    assert copy["src"] == "{{ role_path }}/../../../apps/postgres/{{ item }}"
    assert copy["dest"] == "{{ postgres_root }}/{{ item }}"
    assert copy["mode"] == "0644"
    for name in task["loop"]:
        assert (ROLE / "../../../apps/postgres" / name).is_file()
    # copy compares checksums, so a second run reports no change.
    assert "force" not in copy
    includes = [t.get("ansible.builtin.include_tasks") for t in _tasks("main.yml")]
    assert includes.index("render.yml") < includes.index("up.yml")


def test_secret_files_are_closed_and_the_userlist_is_readable_by_pgbouncer() -> None:
    copies = _file_tasks()
    assert len(copies) == 6
    for task in copies:
        copy = task["ansible.builtin.copy"]
        if copy["dest"].endswith("/pgbouncer_userlist"):
            # PgBouncer runs as 70:70 and reads the userlist through a bind mount.
            assert (copy["group"], copy["mode"]) == ("70", "0640")
        else:
            assert copy["mode"] == "0600"


def test_render_copies_the_four_project_files_into_the_root() -> None:
    (task,) = (
        t for t in _tasks("render.yml") if "ansible.builtin.copy" in t and "loop" in t
    )
    copy = task["ansible.builtin.copy"]
    assert task["loop"] == PROJECT_FILES
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    for name in PROJECT_FILES:
        variables = INPUTS | {
            "item": name,
            "role_path": "/repo/ops/ansible/roles/postgres",
        }
        assert environment.from_string(copy["dest"]).render(**variables) == (
            f"/opt/postgres/{name}"
        )
        assert (
            environment.from_string(copy["src"])
            .render(**variables)
            .endswith(f"/apps/postgres/{name}")
        )
    assert copy["mode"] == "0644"


def test_the_project_files_arrive_before_compose_runs() -> None:
    main = _tasks("main.yml")
    names = [t.get("ansible.builtin.include_tasks") for t in main]
    assert names.index("render.yml") < names.index("up.yml")


def test_the_secrets_directory_is_closed_to_others() -> None:
    directories = [
        t["ansible.builtin.file"]
        for t in _tasks("render.yml")
        if "ansible.builtin.file" in t
    ]
    assert len(directories) == 2
    assert directories[0]["path"] == "{{ postgres_root }}/.secrets"
    assert directories[0]["state"] == "directory"
    assert directories[0]["mode"] == "0700"
    assert directories[1]["path"] == "{{ postgres_root }}/.secrets/pgbackrest"
    assert directories[1]["state"] == "directory"
    assert directories[1]["owner"] == "root"
    assert directories[1]["group"] == "999"
    assert directories[1]["mode"] == "0750"


def test_every_task_that_handles_a_secret_value_sets_no_log() -> None:
    handling = [t for t in _tasks("render.yml") if "lookup(" in str(t)]
    assert len(handling) == 5
    for task in handling:
        assert task["no_log"] is True
        assert task["diff"] is False


def test_the_auth_key_file_is_closed_and_compose_only_names_its_path() -> None:
    (task,) = (
        t
        for t in _file_tasks()
        if t["ansible.builtin.copy"]["dest"].endswith("/.secrets/ts_authkey")
    )
    copy = task["ansible.builtin.copy"]
    assert copy["mode"] == "0600"
    assert task["no_log"] is True
    assert "postgres_ts_authkey_ref" in copy["content"]
    compose = yaml.safe_load((APP / "compose.yaml").read_text())["services"]["ts"]
    assert compose["environment"]["TS_AUTHKEY"] == "file:/run/secrets/ts_authkey"
    assert "./.secrets/ts_authkey:/run/secrets/ts_authkey:ro" in compose["volumes"]
    assert "ts_authkey_ref" not in str(compose)


def test_the_environment_file_holds_no_secret_and_every_secret_is_looked_up() -> None:
    (env_task,) = (t for t in _file_tasks() if "lookup(" not in str(t))
    assert env_task["ansible.builtin.copy"]["dest"].endswith("/.env")
    looked_up = str([t for t in _tasks("render.yml") if "lookup(" in str(t)])
    for name in [*REFS, "postgres_role_password_refs"]:
        assert name in looked_up


def test_rendered_env_file_sets_all_compose_variables() -> None:
    (env_task,) = (t for t in _file_tasks() if "lookup(" not in str(t))
    environment = _environment()
    rendered = environment.from_string(
        env_task["ansible.builtin.copy"]["content"]
    ).render(**INPUTS)
    lines = rendered.splitlines()
    assert "POSTGRES_DATA_DIR=/var/lib/postgres" in lines
    assert "POSTGRES_LOG_DIR=/var/log/postgres" in lines
    assert "POSTGRES_OVERLAY_HOST=postgres-prod" in lines


def _storage_env_lines(inputs: dict[str, object]) -> list[str]:
    (env_task,) = (t for t in _file_tasks() if "lookup(" not in str(t))
    environment = _environment().overlay(trim_blocks=True, lstrip_blocks=True)
    rendered = environment.from_string(
        env_task["ansible.builtin.copy"]["content"]
    ).render(**inputs)
    return rendered.splitlines()


def test_default_storage_keeps_the_host_bind_mounts() -> None:
    lines = _storage_env_lines(INPUTS)
    assert lines == [
        "REGISTRY_CACHE_HOST=registry.example.invalid",
        "POSTGRES_DATA_DIR=/var/lib/postgres",
        "POSTGRES_LOG_DIR=/var/log/postgres",
        "COMPOSE_PROFILES=tailscale",
        "POSTGRES_OVERLAY_HOST=postgres-prod",
    ]
    options = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())[
        "argument_specs"
    ]["main"]["options"]
    assert options["postgres_storage"]["default"] == "host"


@pytest.mark.parametrize("suffix", ["-19", ""])
def test_docker_storage_renders_the_configured_volumes(suffix: str) -> None:
    data_volume = f"postgres-data{suffix}"
    log_volume = f"postgres-logs{suffix}"
    inputs = DOCKER_INPUTS | {
        "postgres_data_volume": data_volume,
        "postgres_log_volume": log_volume,
    }
    lines = _storage_env_lines(inputs)
    assert not [line for line in lines if "_DIR=" in line]
    assert "POSTGRES_MOUNT_TYPE=volume" in lines
    assert f"POSTGRES_DATA_SOURCE={data_volume}" in lines
    assert f"POSTGRES_LOG_SOURCE={log_volume}" in lines
    assert "COMPOSE_FILE=compose.yaml:compose.docker-volumes.yaml" in lines
    (task,) = (t for t in _tasks("render.yml") if "ansible.builtin.template" in t)
    assert task["when"] == "postgres_storage == 'docker'"
    template = task["ansible.builtin.template"]
    assert template["dest"] == "{{ postgres_root }}/compose.docker-volumes.yaml"
    source = Path(template["src"].replace("{{ role_path }}", str(ROLE)))
    declared = yaml.safe_load(
        _environment().from_string(source.read_text()).render(**inputs)
    )
    assert declared["volumes"] == {data_volume: None, log_volume: None}


def test_docker_storage_gives_the_volumes_to_the_image_owner() -> None:
    (task,) = (t for t in _tasks("up.yml") if "image's owner" in t.get("name", ""))
    argv = task["ansible.builtin.command"]["argv"]
    assert task["when"] == "postgres_storage == 'docker'"
    assert argv[argv.index("postgres") :] == [
        "postgres",
        "999:999",
        "/var/lib/postgresql/data/pgdata",
        "/var/log/postgresql",
    ]
    assert argv[argv.index("--user") + 1] == "0:0"
    assert argv[argv.index("--cap-add") + 1] == "CHOWN"


@pytest.mark.parametrize("enabled", [True, False])
def test_rendered_secret_files_use_lookup_and_expected_destinations(
    enabled: bool,
) -> None:
    inputs = INPUTS.copy()
    if not enabled:
        inputs["postgres_tailscale_enabled"] = False
        del inputs["postgres_overlay_host"], inputs["postgres_ts_authkey_ref"]
    assert _passes(inputs)
    environment = _environment()
    lookups = []

    def lookup(_plugin: str, command: str) -> str:
        lookups.append(command)
        return "fake-secret"

    environment.globals["lookup"] = lookup
    environment.filters["quote"] = shlex.quote
    environment.filters["urlencode"] = lambda value: str(value)
    dests = set()
    for task in _file_tasks():
        if not environment.compile_expression(task.get("when", "true"))(**inputs):
            continue
        copy = task["ansible.builtin.copy"]
        dest = environment.from_string(copy["dest"]).render(**inputs)
        dests.add(dest.removeprefix("/opt/postgres/"))
        if "lookup(" in copy["content"]:
            rendered = environment.from_string(copy["content"]).render(**inputs)
            assert "fake-secret" in rendered
    exporter = (
        environment.from_string(
            next(
                t["ansible.builtin.copy"]["content"]
                for t in _file_tasks()
                if t["ansible.builtin.copy"]["dest"].endswith("postgres-exporter.env")
            )
        )
        .render(**INPUTS)
        .splitlines()
    )
    # The role must connect as a role that provisioning creates.
    assert "DATA_SOURCE_USER=exporter_postgres" in exporter
    assert dests == {
        ".env",
        ".secrets/postgres_password",
        ".secrets/pgbouncer_userlist",
        ".secrets/postgres-exporter.env",
        ".secrets/pgbouncer-exporter.env",
    } | ({".secrets/ts_authkey"} if enabled else set())
    auth_key = INPUTS["postgres_ts_authkey_ref"]
    assert any(command.endswith(f" {auth_key}") for command in lookups) is enabled


def test_the_specs_require_every_variable_the_tasks_check() -> None:
    options = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())[
        "argument_specs"
    ]["main"]["options"]
    optional = {
        "postgres_storage",
        "postgres_data_dir",
        "postgres_log_dir",
        "postgres_overlay_host",
        "postgres_ts_authkey_ref",
    }
    required = {name for name, option in options.items() if option.get("required")}
    assert required == set(INPUTS) - optional
    assert not any(options[name].get("required") for name in optional)
    assert set(options) - required == optional | {
        *DOCKER_VOLUME_NAMES,
        "postgres_archive_mode",
        "postgres_limits",
        "postgres_tailscale_enabled",
    }


def test_playbook_applies_the_role_to_the_postgres_group() -> None:
    plays = yaml.safe_load((ANSIBLE / "playbooks" / "postgres.yml").read_text())
    assert plays[0]["hosts"] == "postgres"
    assert plays[0]["become"] is True
    assert plays[0]["roles"] == ["postgres"]


def test_proof_playbook_checks_pg_up_databases_and_each_login() -> None:
    (play,) = yaml.safe_load((ANSIBLE / "playbooks" / "postgres-proof.yml").read_text())
    assert play["hosts"] == "postgres"
    text = (ANSIBLE / "playbooks" / "postgres-proof.yml").read_text()
    assert "pg_up 1" in text
    assert play["vars"]["postgres_proof_databases"] == [
        "factory",
        "gateway",
        "graph",
        "temporal",
        "temporal_visibility",
    ]
    tasks = play["tasks"]
    # Only the optional Tailscale login leaves the data host.
    tailscale = tasks[-1]
    assert [t["name"] for t in tasks if t.get("delegate_to") == "localhost"] == [
        tailscale["name"]
    ]
    assert tailscale["when"] == "postgres_service_host is defined"
    assert not _environment().compile_expression(tailscale["when"])()
    assert tailscale["no_log"] is True
    argv = tailscale["ansible.builtin.command"]["argv"]
    assert argv[argv.index("-h") + 1] == "{{ postgres_service_host }}"
    assert "postgres_overlay_host" not in text
    # Each login pair runs SELECT 1 through psql in the postgres container,
    # and the password reaches psql by name only, never in the command line.
    login = tasks[-2]
    assert login["loop"] == "{{ postgres_proof_logins }}"
    argv = login["ansible.builtin.command"]["argv"]
    assert argv[:7] == ["docker", "compose", "exec", "-T", "-e", "PGPASSWORD", "-e"]
    assert argv[argv.index("postgres") :][:2] == ["postgres", "psql"]
    assert argv[argv.index("-h") + 1] == "pgbouncer"
    assert argv[-2:] == ["-Atc", "SELECT 1"]
    assert login["no_log"] is True
    assert "PGPASSWORD" in login["environment"]
    assert not any("PGPASSWORD=" in arg for arg in argv)
    # The service name is checked only when given, and a bad value fails early.
    first = tasks[0]
    assert first["when"] == "postgres_service_host is defined"
    first = first["ansible.builtin.assert"]
    assert any(r"^[A-Za-z0-9.-]+\Z" in condition for condition in first["that"])
    assert "svc:postgres" in first["fail_msg"]
    # Every login role is one that provisioning creates.
    assert {pair[0] for pair in play["vars"]["postgres_proof_logins"]} <= set(
        PROVISIONED
    )


def test_proof_playbook_bounds_the_exporter_read_with_a_timeout() -> None:
    (play,) = yaml.safe_load((ANSIBLE / "playbooks" / "postgres-proof.yml").read_text())
    (read,) = [t for t in play["tasks"] if "pg_up" in t["name"]]
    argv = read["ansible.builtin.command"]["argv"]
    # A stalled exporter must fail the attempt so `retries` can start.
    inner = argv.index("postgres") + 1
    assert argv[inner : inner + 3] == ["timeout", "10", "bash"]
    assert read["retries"] == 6


def test_check_mode_skips_starting_and_provisioning_postgres() -> None:
    include = _tasks("main.yml")[-1]
    assert include["ansible.builtin.include_tasks"] == "up.yml"
    assert include["when"] == "not ansible_check_mode"


def test_provisioning_runs_between_postgres_and_the_dependent_services() -> None:
    up = _tasks("up.yml")
    database_up = ["docker", "compose", "up", "-d", "--wait", "postgres"]
    project_up = ["docker", "compose", "up", "-d", "--wait", "--remove-orphans"]
    steps = [
        t.get("ansible.builtin.include_tasks")
        or t.get("ansible.builtin.command", {}).get("argv")
        for t in up
    ]
    assert (
        steps.index(database_up)
        < steps.index("provision.yml")
        < steps.index(project_up)
    )


def test_provisioning_sends_every_role_password_and_the_sql_to_psql() -> None:
    slurp, run = _tasks("provision.yml")
    assert slurp["ansible.builtin.slurp"]["src"] == "{{ postgres_root }}/provision.sql"
    command = run["ansible.builtin.command"]
    assert command["argv"][:5] == ["docker", "compose", "exec", "-T", "postgres"]
    assert "ON_ERROR_STOP=1" in command["argv"]
    assert run["no_log"] is True
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.globals["lookup"] = lambda _, command: f"pw-{command}'x"
    environment.filters["quote"] = shlex.quote
    environment.filters["b64decode"] = lambda _: "SELECT 1;"
    stdin = environment.from_string(command["stdin"]).render(
        **INPUTS, postgres_provision_sql={"content": ""}
    )
    for role in PROVISIONED:
        secret = f"pw-fake-lookup op://fake-vault/{role}/password''x"
        assert f"\\set {role}_password '{secret}'" in stdin
    assert stdin.rstrip().endswith("SELECT 1;")


@dataclass
class Run:
    commands: list[str]
    failed: bool


def _container(service: str, state: str = "running", health: str = "healthy") -> dict:
    return {"Service": service, "State": state, "Health": health}


def _lines(containers: list[dict]) -> str:
    return "\n".join(json.dumps(container) for container in containers)


def _run_up(
    tmp_path: Path,
    ps: str | None = None,
    *,
    image: bool = True,
    networks: tuple[str, ...] = (),
    **inputs: object,
) -> Run:
    if ps is None:
        ps = _lines([_container(service) for service in SERVICES])
    docker = tmp_path / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    build = tmp_path / "build.sh"
    build.write_text(FAKE_BUILD)
    build.chmod(build.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "log"
    log.touch()
    environment = _environment()
    environment.filters["from_json"] = json.loads
    native = jinja2.nativetypes.NativeEnvironment(undefined=jinja2.StrictUndefined)
    native.filters.update(environment.filters)
    variables: dict = {
        "postgres_root": str(tmp_path),
        "postgres_storage": "host",
        **inputs,
    }
    failed = False
    for task in _tasks("up.yml"):
        if "ansible.builtin.command" not in task:
            continue
        command = task["ansible.builtin.command"]
        assert command["chdir"] == "{{ postgres_root }}"
        loop = task.get("loop")
        if isinstance(loop, str):
            # Only "{{ <registered>.results }}" loops occur in this role.
            loop = variables[loop.strip("{ }").removesuffix(".results")]["results"]
        results = []
        for item in loop or [None]:
            scope = variables | {"item": item}
            if not environment.compile_expression(task.get("when", "true"))(**scope):
                continue
            argv = [
                environment.from_string(arg).render(**scope) for arg in command["argv"]
            ]
            if argv[0] == "docker":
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
                    "FAKE_NO_IMAGE": "" if image else "1",
                    "FAKE_NETWORKS": " ".join(networks),
                },
            )
            results.append(
                {
                    "item": item,
                    "rc": result.returncode,
                    "stdout": result.stdout,
                    "stdout_lines": result.stdout.splitlines(),
                }
            )
        if "register" in task:
            variables[task["register"]] = (
                {"results": results} if loop else (results or [{"rc": 0}])[0]
            )
        for name, expression in task.get("vars", {}).items():
            variables[name] = (
                native.from_string(expression).render(**variables)
                if isinstance(expression, str)
                else expression
            )
        failed = (
            "failed_when" not in task and any(r["rc"] != 0 for r in results)
        ) or not all(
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
        f"image inspect {IMAGE}",
        "network inspect backup",
        "network inspect temporal",
        "network create backup",
        "network create temporal",
        "up -d --wait postgres",
        "up -d --wait --remove-orphans",
        "ps --all --format json",
        "exec -T postgres pg_isready -U postgres -d postgres",
    ]


@pytest.mark.parametrize("enabled", [True, False])
def test_tailscale_profile_controls_the_running_services(
    tmp_path: Path, enabled: bool
) -> None:
    inputs = {} if enabled else {"postgres_tailscale_enabled": False}
    services = _services(_env_lines(**inputs))
    assert set(services) == set(SERVICES) - (set() if enabled else {"ts"})
    run = _run_up(tmp_path, _lines([_container(s) for s in services]), **inputs)
    assert not run.failed
    if not enabled:
        assert run.commands.index("--profile tailscale rm --stop --force ts") < (
            run.commands.index("up -d --wait --remove-orphans")
        )


def test_up_creates_a_missing_network_before_compose_starts(tmp_path: Path) -> None:
    run = _run_up(tmp_path, networks=("backup",))
    assert not run.failed
    assert run.commands[1:6] == [
        "network inspect backup",
        "network inspect temporal",
        "network create temporal",
        "up -d --wait postgres",
        "up -d --wait --remove-orphans",
    ]


def test_a_second_apply_creates_no_network(tmp_path: Path) -> None:
    run = _run_up(tmp_path, networks=tuple(NETWORKS))
    assert not run.failed
    assert not [c for c in run.commands if c.startswith("network create")]
    assert run.commands[1:5] == [
        "network inspect backup",
        "network inspect temporal",
        "up -d --wait postgres",
        "up -d --wait --remove-orphans",
    ]


def test_compose_keeps_both_networks_external() -> None:
    networks = yaml.safe_load((APP / "compose.yaml").read_text())["networks"]
    assert all(networks[name] == {"external": True} for name in NETWORKS)


def test_up_builds_the_image_before_compose_when_it_is_missing(tmp_path: Path) -> None:
    run = _run_up(tmp_path, image=False)
    assert not run.failed
    assert run.commands[:3] == [
        f"image inspect {IMAGE}",
        f"build.sh {IMAGE}",
        "network inspect backup",
    ]


def test_up_delivers_the_build_files_only_when_the_image_is_missing() -> None:
    (task,) = (
        t for t in _tasks("up.yml") if "ansible.builtin.copy" in t and "loop" in t
    )
    assert [item["name"] for item in task["loop"]] == BUILD_FILES
    assert task["when"] == "postgres_image.rc != 0"
    assert task["ansible.builtin.copy"]["dest"] == "{{ postgres_root }}/{{ item.name }}"


def test_unhealthy_service_fails_the_gate(tmp_path: Path) -> None:
    containers = [_container(s) for s in SERVICES if s != "pgbouncer"]
    containers.append(_container("pgbouncer", health="unhealthy"))
    run = _run_up(tmp_path, ps=_lines(containers))
    assert run.failed
    assert run.commands[-1] == "ps --all --format json"


def test_compose_runs_the_image_the_build_task_produces() -> None:
    (build,) = (
        t
        for t in _tasks("up.yml")
        if t.get("name") == "up | Build the shared-postgres image"
    )
    built_tag = build["ansible.builtin.command"]["argv"][1]
    compose = yaml.safe_load((APP / "compose.yaml").read_text())
    assert built_tag == IMAGE
    assert compose["services"]["postgres"]["image"] == built_tag


def test_no_file_in_the_compose_project_or_role_names_the_17_image() -> None:
    files = [
        path
        for root in (APP, ROLE)
        for path in root.rglob("*")
        if path.is_file() and "tests" not in path.relative_to(root).parts
    ]
    assert files
    assert [
        p for p in files if "shared-postgres:17" in p.read_text(errors="replace")
    ] == []


def test_no_all_zero_digest_ships_in_the_compose_project_or_role() -> None:
    zero_digest = "sha256:" + "0" * 64
    files = [
        path
        for root in (APP, ROLE)
        for path in root.rglob("*")
        if path.is_file() and "tests" not in path.relative_to(root).parts
    ]
    assert files
    assert [p for p in files if zero_digest in p.read_text(errors="replace")] == []


DEFAULT_LIMITS = {
    "postgres": "4g",
    "pgbouncer": "256m",
    "postgres-exporter": "128m",
    "pgbouncer-exporter": "128m",
    "ts": "256m",
}


def _env_lines(**extra: object) -> list[str]:
    return _storage_env_lines(INPUTS | extra)


def _services(lines: list[str]) -> dict[str, dict]:
    """Interpolate compose.yaml the way Compose does from the rendered .env."""
    values = dict(line.split("=", 1) for line in lines)

    def value(match: re.Match[str]) -> str:
        return values.get(match[1]) or match[2] or ""

    text = re.sub(
        r"\$\{(\w+)(?::[-?]([^}]*))?\}", value, (APP / "compose.yaml").read_text()
    )
    profiles = values.get("COMPOSE_PROFILES", "").split(",")
    return {
        name: service
        for name, service in yaml.safe_load(text)["services"].items()
        if not service.get("profiles")
        or set(service["profiles"]).intersection(profiles)
    }


def test_limits_from_the_input_cap_every_service() -> None:
    limits = {
        name: {"mem_limit": f"{n}00m", "cpus": f"0.{n}"}
        for n, name in enumerate(SERVICES, 1)
    }
    services = _services(_env_lines(postgres_limits=limits))
    assert set(services) == set(limits)
    for name, limit in limits.items():
        assert services[name]["mem_limit"] == limit["mem_limit"]
        assert services[name]["cpus"] == float(limit["cpus"])


def test_oom_score_adj_from_the_input_reaches_the_compose_config() -> None:
    limits = {name: {"oom_score_adj": n * 100 - 500} for n, name in enumerate(SERVICES)}
    services = _services(_env_lines(postgres_limits=limits))
    assert {n: s["oom_score_adj"] for n, s in services.items()} == {
        name: limit["oom_score_adj"] for name, limit in limits.items()
    }


def test_a_partial_limit_input_leaves_the_other_values_at_their_defaults() -> None:
    services = _services(_env_lines(postgres_limits={"postgres": {"cpus": 2}}))
    assert services["postgres"]["cpus"] == 2
    assert services["postgres"]["mem_limit"] == "4g"
    assert services["postgres-exporter"]["cpus"] == 0


def test_no_limit_input_leaves_the_compose_config_unchanged() -> None:
    lines = _env_lines()
    assert not [
        line for line in lines if "LIMIT" in line or "CPUS" in line or "OOM" in line
    ]
    services = _services(lines)
    assert {n: s["mem_limit"] for n, s in services.items()} == DEFAULT_LIMITS
    assert {s["cpus"] for s in services.values()} == {0}
    assert {s["oom_score_adj"] for s in services.values()} == {0}


@pytest.mark.parametrize(
    "bad",
    [
        {"unknown": {"mem_limit": "1g"}},
        {"postgres": {"oom_score_adj": 1001}},
        {"postgres": {"oom_score_adj": "low"}},
        {"postgres": {"mem_limit": "lots"}},
        {"postgres": {"cpus": "all"}},
    ],
)
def test_the_checks_refuse_bad_limits(bad: dict) -> None:
    assert _passes(INPUTS | {"postgres_limits": {"postgres": {"mem_limit": "2g"}}})
    assert not _passes(INPUTS | {"postgres_limits": bad})


def test_archive_mode_renders_into_env_and_compose() -> None:
    assert "archive_mode=off" in _services(_env_lines())["postgres"]["command"]
    lines = _env_lines(postgres_archive_mode="on")
    assert "POSTGRES_ARCHIVE_MODE=on" in lines
    assert "archive_mode=on" in _services(lines)["postgres"]["command"]


def test_the_checks_refuse_invalid_archive_mode() -> None:
    assert _passes(INPUTS | {"postgres_archive_mode": "on"})
    assert _passes(INPUTS | {"postgres_archive_mode": "off"})
    assert not _passes(INPUTS | {"postgres_archive_mode": "always"})


def test_backup_installs_pgbackrest_script_and_systemd_units() -> None:
    includes = [t.get("ansible.builtin.include_tasks") for t in _tasks("main.yml")]
    assert "backup.yml" in includes
    backup_tasks = _tasks("backup.yml")
    script_task = backup_tasks[0]["ansible.builtin.copy"]
    assert script_task["src"].endswith("/apps/postgres/backup/postgres-pgbackrest.sh")
    assert script_task["dest"] == "/usr/local/libexec/postgres-pgbackrest.sh"
    assert script_task["mode"] == "0755"
    assert (ROLE / "../../../apps/postgres/backup/postgres-pgbackrest.sh").is_file()

    unit_task = backup_tasks[1]
    assert unit_task["loop"] == [
        "postgres-pgbackrest.service",
        "postgres-pgbackrest.timer",
    ]
    assert unit_task["ansible.builtin.copy"]["dest"] == "/etc/systemd/system/{{ item }}"
    assert unit_task["ansible.builtin.copy"]["mode"] == "0644"
    for unit in unit_task["loop"]:
        assert (ROLE / "../../../apps/postgres/backup" / unit).is_file()


def test_up_creates_pgbackrest_stanza_and_enables_timer_when_archiving_on(
    tmp_path: Path,
) -> None:
    off_run = _run_up(tmp_path)
    assert not off_run.failed
    assert not any("pgbackrest" in cmd for cmd in off_run.commands)

    run = _run_up(tmp_path, postgres_archive_mode="on")
    assert not run.failed
    stanza_idx = run.commands.index(
        "exec -T postgres pgbackrest --stanza=main stanza-create"
    )
    check_idx = run.commands.index("exec -T postgres pgbackrest --stanza=main check")
    assert stanza_idx < check_idx

    timer_task = next(
        t for t in _tasks("up.yml") if "ansible.builtin.systemd_service" in t
    )
    service = timer_task["ansible.builtin.systemd_service"]
    assert service["name"] == "postgres-pgbackrest.timer"
    assert service["daemon_reload"] is True
    assert service["enabled"] is True
    assert service["state"] == "started"
    assert timer_task["when"] == "(postgres_archive_mode | default('off')) == 'on'"
