"""Keep the Temporal server's two data volumes new, separate and valueless."""

from pathlib import Path

import pytest
import yaml
from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "temporal_volumes"
PLAYBOOK = ANSIBLE / "playbooks" / "lab-temporal-volumes.yml"
# Obviously fake values: the real ones belong to the deployment repository.
FAKE = {
    "temporal_volumes_vg": "fake-vg",
    "temporal_volumes_data_size": "1G",
    "temporal_volumes_data_path": "/fake/data",
    "temporal_volumes_logs_size": "1M",
    "temporal_volumes_logs_path": "/fake/logs",
    "temporal_volumes_logs_owner": "1",
}


def _load(path: Path):
    return yaml.safe_load(path.read_text())


def _options() -> dict:
    return _load(ROLE / "meta" / "argument_specs.yml")["argument_specs"]["main"][
        "options"
    ]


def _lvm_calls() -> list[dict]:
    tasks = _load(ROLE / "tasks" / "main.yml")
    return [
        t
        for t in tasks
        if t.get("ansible.builtin.include_role", {}).get("name") == "lvm_volume"
    ]


@pytest.mark.parametrize("name", sorted(FAKE))
def test_each_variable_is_required_and_valueless(name: str) -> None:
    option = _options()[name]
    assert option["required"] is True
    assert "default" not in option


def test_the_specs_declare_only_the_required_variables() -> None:
    assert sorted(_options()) == sorted(FAKE)


def test_no_defaults_file_sets_a_value() -> None:
    assert not (ROLE / "defaults").exists()


@pytest.mark.parametrize("name", sorted(n for n in FAKE if n.endswith("_size")))
def test_the_specs_reject_a_missing_size(name: str) -> None:
    spec = {
        k: {"type": v["type"], "required": v["required"]} for k, v in _options().items()
    }
    params = {k: v for k, v in FAKE.items() if k != name}
    result = ArgumentSpecValidator(spec).validate(params)
    assert name in str(result.error_messages)


def test_the_specs_accept_the_fake_values() -> None:
    spec = {
        k: {"type": v["type"], "required": v["required"]} for k, v in _options().items()
    }
    assert not ArgumentSpecValidator(spec).validate(FAKE).error_messages


def test_two_volumes_with_new_names_and_never_the_dev_name() -> None:
    names = [call["vars"]["lvm_volume_lv"] for call in _lvm_calls()]
    assert names == ["temporal-pgdata", "temporal-pglogs"]
    assert "temporal-dev" not in names


def test_each_volume_takes_its_size_path_and_group_from_the_role_variables() -> None:
    data, logs = (call["vars"] for call in _lvm_calls())
    assert data["lvm_volume_size"] == "{{ temporal_volumes_data_size }}"
    assert data["lvm_volume_path"] == "{{ temporal_volumes_data_path }}"
    assert logs["lvm_volume_size"] == "{{ temporal_volumes_logs_size }}"
    assert logs["lvm_volume_path"] == "{{ temporal_volumes_logs_path }}"
    assert logs["lvm_volume_owner"] == "{{ temporal_volumes_logs_owner }}"
    for call in (data, logs):
        assert call["lvm_volume_vg"] == "{{ temporal_volumes_vg }}"


def test_pgdata_is_owned_by_postgres_after_both_volumes() -> None:
    tasks = _load(ROLE / "tasks" / "main.yml")
    ((index, task),) = (
        (i, t) for i, t in enumerate(tasks) if "ansible.builtin.file" in t
    )
    file = task["ansible.builtin.file"]
    assert file["path"] == "{{ temporal_volumes_data_path }}/pgdata"
    assert file["state"] == "directory"
    assert str(file["owner"]) == "999"
    assert file["mode"] == "0700"
    assert index == len(tasks) - 1
    assert len(_lvm_calls()) == 2


def test_the_playbook_names_a_placeholder_group_and_no_host() -> None:
    (play,) = _load(PLAYBOOK)
    assert play["hosts"] == "temporal_volumes"
    assert play["become"] is True
    assert play["roles"] == ["temporal_volumes"]
