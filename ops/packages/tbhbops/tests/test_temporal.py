"""Check the Temporal role's input checks, mount checks, file modes and no_log."""

import re
from pathlib import Path

import jinja2
import pytest
import yaml
from ansible.plugins.filter.core import to_bool

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "temporal"
REFS = ["temporal_app_ref"]
INPUTS = {
    "temporal_root": "/fake/root",
    "temporal_overlay_host": "fake-host",
    "temporal_postgres_host": "fake-postgres",
    "temporal_secrets_vault": "fake-vault",
    "temporal_otlp_endpoint": "https://otlp.example.test/otlp",
    **{name: f"op://fake-vault/{name}/password" for name in REFS},
}


def _tasks(name: str) -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / name).read_text())


def _assertions() -> list[str]:
    task = next(t for t in _tasks("main.yml") if "ansible.builtin.assert" in t)
    return task["ansible.builtin.assert"]["that"]


def _passes(inputs: dict[str, str]) -> bool:
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.filters["bool"] = to_bool
    environment.tests["match"] = lambda value, pattern: bool(re.match(pattern, value))
    return all(
        environment.compile_expression(expression)(**inputs)
        for expression in _assertions()
    )


def test_the_checks_accept_one_secret_reference() -> None:
    assert _passes(INPUTS)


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
def test_the_checks_refuse_a_reference_that_is_not_a_secret_reference(
    name: str, bad: str
) -> None:
    assert not _passes(INPUTS | {name: bad})


def test_the_checks_refuse_an_unnamed_vault() -> None:
    assert not _passes(INPUTS | {"temporal_secrets_vault": "bad/vault"})


@pytest.mark.parametrize("bad", ["", "bad host", "host:5432", "host/path"])
def test_the_checks_refuse_a_postgres_host_that_is_not_a_host_name(bad: str) -> None:
    assert not _passes(INPUTS | {"temporal_postgres_host": bad})


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "otlp.example.test",
        "ftp://otlp.example.test",
        "https://otlp.example.test/a b",
        "https://otlp.example.test/$x",
        "https://",
    ],
)
def test_the_checks_refuse_an_otlp_endpoint_that_is_not_an_http_url(bad: str) -> None:
    assert not _passes(INPUTS | {"temporal_otlp_endpoint": bad})


@pytest.mark.parametrize(
    "good", ["http://otlp.example.test:4318", "https://otlp.example.test/otlp"]
)
def test_the_checks_accept_an_otlp_http_base_url(good: str) -> None:
    assert _passes(INPUTS | {"temporal_otlp_endpoint": good})


def _socket_tasks() -> tuple[dict, dict]:
    tasks = _tasks("render.yml")
    stat = next(t for t in tasks if "ansible.builtin.stat" in t)
    check = next(
        t
        for t in tasks
        if "ansible.builtin.assert" in t and "temporal_docker_socket" in str(t)
    )
    return stat, check


def test_the_docker_group_is_read_from_the_followed_socket() -> None:
    stat, check = _socket_tasks()
    args = stat["ansible.builtin.stat"]
    assert args["path"] == "/var/run/docker.sock"
    assert args["follow"] is True
    assert stat["register"] == "temporal_docker_socket"
    tasks = _tasks("render.yml")
    env = next(i for i, t in enumerate(tasks) if "/.env" in str(t))
    assert tasks.index(stat) < tasks.index(check) < env


def _socket_passes(**socket: object) -> bool:
    _, check = _socket_tasks()
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    variables = {"temporal_docker_socket": {"stat": socket}}
    return all(
        environment.compile_expression(expression)(**variables)
        for expression in check["ansible.builtin.assert"]["that"]
    )


def test_a_docker_socket_with_a_numeric_group_passes() -> None:
    assert _socket_passes(exists=True, issock=True, gid=998)


@pytest.mark.parametrize(
    "socket",
    [
        {"exists": False},
        {"exists": True, "issock": False, "gid": 998},
        {"exists": True, "issock": True, "gid": "docker"},
        {"exists": True, "issock": True, "gid": -1},
    ],
)
def test_a_missing_or_invalid_docker_socket_is_reported(socket: dict) -> None:
    assert not _socket_passes(**socket)


def test_the_compose_environment_file_holds_the_variables_compose_requires() -> None:
    copy = next(
        t["ansible.builtin.copy"]
        for t in _file_tasks()
        if t["ansible.builtin.copy"]["dest"].endswith("/.env")
    )
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    environment.filters["bool"] = to_bool
    rendered = environment.from_string(copy["content"]).render(
        **INPUTS, temporal_docker_socket={"stat": {"gid": 998}}
    )
    assert dict(line.split("=", 1) for line in rendered.splitlines()) == {
        "TEMPORAL_OVERLAY_HOST": "fake-host",
        "COMPOSE_PROFILES": "tailscale",
        "DOCKER_GID": "998",
        "TEMPORAL_OTLP_ENDPOINT": "https://otlp.example.test/otlp",
        "TEMPORAL_ENVIRONMENT": "production",
    }
    assert copy["mode"] == "0600"


def test_the_role_mounts_no_volume_and_checks_none() -> None:
    main = _tasks("main.yml")
    assert "mountpoint" not in str(main)
    assert "temporal_data_path" not in str(main)


def _file_tasks() -> list[dict]:
    return [t for t in _tasks("render.yml") if "ansible.builtin.copy" in t]


def test_every_environment_and_secret_file_has_mode_0600() -> None:
    copies = _file_tasks()
    assert len(copies) == 2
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
    assert len(handling) == 1
    for task in handling:
        assert task["no_log"] is True
        assert task["diff"] is False


def test_the_environment_file_holds_no_secret_and_every_secret_is_looked_up() -> None:
    (env,) = (t for t in _file_tasks() if "lookup(" not in str(t))
    assert env["ansible.builtin.copy"]["dest"].endswith("/.env")
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.filters["bool"] = to_bool
    lookup_tasks = [
        t
        for t in _tasks("render.yml")
        if "lookup(" in str(t)
        and environment.compile_expression(t.get("when", "true"))(
            temporal_tailscale_enabled=False
        )
    ]
    (application,) = lookup_tasks
    assert application["ansible.builtin.copy"]["dest"].endswith(
        "/.secrets/temporal.env"
    )
    assert "temporal_app_ref" in application["ansible.builtin.copy"]["content"]


def test_the_specs_require_every_variable_the_tasks_check() -> None:
    options = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())[
        "argument_specs"
    ]["main"]["options"]
    required = {name for name, option in options.items() if option.get("required")}
    assert required == set(INPUTS) - {"temporal_overlay_host"} | {
        "temporal_lookup_command"
    }
    assert set(options) - required == {
        "temporal_overlay_host",
        "temporal_tailscale_enabled",
        "temporal_limits",
        "temporal_environment",
    }


def test_playbook_applies_the_role_to_the_temporal_group() -> None:
    plays = yaml.safe_load((ANSIBLE / "playbooks/temporal.yml").read_text())
    assert plays[0]["hosts"] == "temporal"
    assert plays[0]["become"] is True
    assert plays[0]["roles"] == ["temporal"]
