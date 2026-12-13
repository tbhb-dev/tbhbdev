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


def test_render_does_not_access_the_docker_socket() -> None:
    assert "/var/run/docker.sock" not in str(_tasks("render.yml"))


def test_the_compose_environment_file_holds_the_variables_compose_requires() -> None:
    copy = next(
        t["ansible.builtin.copy"]
        for t in _file_tasks()
        if t["ansible.builtin.copy"]["dest"].endswith("/.env")
    )
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    environment.filters["bool"] = to_bool
    rendered = environment.from_string(copy["content"]).render(
        registry_cache_host="registry.example.invalid", **INPUTS
    )
    assert dict(line.split("=", 1) for line in rendered.splitlines()) == {
        "REGISTRY_CACHE_HOST": "registry.example.invalid",
        "TEMPORAL_OVERLAY_HOST": "fake-host",
        "COMPOSE_PROFILES": "tailscale",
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
    }


def test_playbook_applies_the_role_to_the_temporal_group() -> None:
    plays = yaml.safe_load((ANSIBLE / "playbooks/temporal.yml").read_text())
    assert plays[0]["hosts"] == "temporal"
    assert plays[0]["become"] is True
    assert plays[0]["roles"] == ["temporal"]
