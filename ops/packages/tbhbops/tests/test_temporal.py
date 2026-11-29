"""Check the Temporal role's input checks, mount checks, file modes and no_log."""

import re
from pathlib import Path

import jinja2
import pytest
import yaml

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "temporal"
REFS = [
    "temporal_postgres_ref",
    "temporal_app_ref",
    "temporal_exporter_ref",
    "temporal_object_store_ref",
    "temporal_backup_passphrase_ref",
]
INPUTS = {
    "temporal_root": "/fake/root",
    "temporal_data_path": "/fake/data",
    "temporal_logs_path": "/fake/logs",
    "temporal_overlay_host": "fake-host",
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
    environment.tests["match"] = lambda value, pattern: bool(re.match(pattern, value))
    return all(
        environment.compile_expression(expression)(**inputs)
        for expression in _assertions()
    )


def test_the_checks_accept_five_secret_references() -> None:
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


def test_the_role_refuses_to_run_when_a_volume_is_not_mounted() -> None:
    main = _tasks("main.yml")
    check = next(t for t in main if "mountpoint" in str(t))
    assert check["ansible.builtin.command"]["argv"][:2] == ["mountpoint", "-q"]
    assert check["loop"] == ["{{ temporal_data_path }}", "{{ temporal_logs_path }}"]
    assert check["failed_when"] == "temporal_mount.rc != 0"
    assert check["check_mode"] is False
    include = next(t for t in main if "ansible.builtin.include_tasks" in t)
    assert main.index(check) < main.index(include)


def _file_tasks() -> list[dict]:
    return [t for t in _tasks("render.yml") if "ansible.builtin.copy" in t]


def test_every_environment_and_secret_file_has_mode_0600() -> None:
    copies = _file_tasks()
    assert len(copies) == 3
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
    assert len(handling) == 2
    for task in handling:
        assert task["no_log"] is True
        assert task["diff"] is False


def test_the_environment_file_holds_no_secret_and_every_secret_is_looked_up() -> None:
    (env,) = (t for t in _file_tasks() if "lookup(" not in str(t))
    assert env["ansible.builtin.copy"]["dest"].endswith("/.env")
    looked_up = str([t for t in _tasks("render.yml") if "lookup(" in str(t)])
    for name in REFS:
        assert name in looked_up


def test_the_specs_require_every_variable_the_tasks_check() -> None:
    options = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())[
        "argument_specs"
    ]["main"]["options"]
    assert all(option["required"] for option in options.values())
    assert set(INPUTS) | {"temporal_lookup_command"} == set(options)


def test_playbook_applies_the_role_to_the_temporal_group() -> None:
    plays = yaml.safe_load((ANSIBLE / "playbooks/temporal.yml").read_text())
    assert plays[0]["hosts"] == "temporal"
    assert plays[0]["become"] is True
    assert plays[0]["roles"] == ["temporal"]
