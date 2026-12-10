"""Keep the Temporal worker role a pinned build under a supervised unit."""

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from ansible.module_utils.common.arg_spec import ArgumentSpecValidator
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "temporal_worker"
LOADER = DataLoader()
TASKS = {
    task["name"]: task
    for task in LOADER.load_from_file(
        str(ROLE / "tasks/main.yml"), trusted_as_template=True
    )
}
HANDLER = LOADER.load_from_file(
    str(ROLE / "handlers/main.yml"), trusted_as_template=True
)[0]
# Obviously fake values: the real ones belong to the deployment repository.
FAKE = {
    "temporal_worker_commit": "0123456789abcdefABCD" * 2,
    "temporal_worker_address": "fake.example:7233",
    "temporal_worker_tls_ca": "/fake/ca.pem",
    "temporal_worker_tls_cert": "/fake/client.pem",
    "temporal_worker_tls_key": "/fake/client.key",
}


ROLE_VARS = yaml.safe_load((ROLE / "vars/main.yml").read_text())


def _templar(**variables: object) -> Templar:
    return Templar(loader=LOADER, variables=variables)


def _render(text: str) -> object:
    return _templar(**ROLE_VARS).template(trust_as_template(text))


def _unit(**overrides: str) -> str:
    variables = {
        **FAKE,
        **yaml.safe_load((ROLE / "defaults/main.yml").read_text()),
        **ROLE_VARS,
        "ansible_managed": "managed",
        **overrides,
    }
    source = (ROLE / "templates/temporal-worker.service.j2").read_text()
    return str(_templar(**variables).template(trust_as_template(source)))


def _spec() -> dict:
    options = yaml.safe_load((ROLE / "meta/argument_specs.yml").read_text())[
        "argument_specs"
    ]["main"]["options"]
    return {
        k: {"type": v["type"], "required": v.get("required", False)}
        for k, v in options.items()
    }


def test_playbook_targets_the_worker_group() -> None:
    plays = yaml.safe_load((ANSIBLE / "playbooks/temporal-worker.yml").read_text())
    assert plays[0]["hosts"] == "temporal_worker"
    assert plays[0]["become"] is True
    assert plays[0]["roles"] == ["temporal_worker"]


@pytest.mark.parametrize(
    ("commit", "accepted"),
    [
        ("0123456789abcdefABCD" * 2, True),
        ("01234567", False),
        ("g" * 40, False),
        ("a" * 40 + "\n", False),
    ],
)
def test_pin_requires_full_git_hash(commit: str, accepted: bool) -> None:
    check = TASKS["Validate the worker commit"]["ansible.builtin.assert"]["that"]
    templar = _templar(temporal_worker_commit=commit)
    assert templar.evaluate_expression(check) is accepted


@pytest.mark.parametrize(("status", "found"), [(0, True), (1, False)])
def test_a_missing_bazelisk_stops_the_role(status: int, found: bool) -> None:
    probe = TASKS["Find bazelisk"]
    assert _render(probe["become_user"]) == "agent"
    check = TASKS["Require bazelisk"]["ansible.builtin.assert"]["that"]
    templar = _templar(temporal_worker_bazelisk=SimpleNamespace(rc=status))
    assert templar.evaluate_expression(check) is found


def test_the_checkout_and_build_use_the_pinned_commit_as_agent() -> None:
    checkout = TASKS["Check out the pinned monorepo commit"]
    assert _render(checkout["become_user"]) == "agent"
    assert checkout["ansible.builtin.git"]["version"] == (
        "{{ temporal_worker_commit | lower }}"
    )
    build = TASKS["Build the worker"]
    assert _render(build["become_user"]) == "agent"
    shell = build["ansible.builtin.shell"]
    assert shell["chdir"] == "{{ temporal_worker_checkout }}"
    command = str(_render(shell["cmd"]))
    target = "//factory/workflow-worker/cmd/tbhbdev-workflow-worker"
    assert f"bazelisk build -c opt {target}\n" in command


def test_the_unit_runs_the_worker_as_agent_with_the_role_variables() -> None:
    unit = _unit()
    assert "User=agent\n" in unit
    assert (
        "ExecStart=/usr/local/bin/tbhbdev-workflow-worker -address fake.example:7233"
        " -namespace workflows -task-queue coordination -tls-ca /fake/ca.pem"
        " -tls-cert /fake/client.pem -tls-key /fake/client.key\n"
    ) in unit


def test_the_unit_takes_a_namespace_and_queue_override() -> None:
    unit = _unit(temporal_worker_namespace="other", temporal_worker_task_queue="q")
    assert " -namespace other -task-queue q " in unit


def test_the_unit_restarts_on_failure() -> None:
    assert "Restart=on-failure\n" in _unit()


def test_a_changed_binary_or_unit_restarts_the_service() -> None:
    assert TASKS["Install the worker binary"]["notify"] == "Restart Temporal worker"
    assert TASKS["Install the worker unit"]["notify"] == "Restart Temporal worker"
    assert HANDLER["name"] == "Restart Temporal worker"
    systemd = HANDLER["ansible.builtin.systemd_service"]
    assert systemd["name"] == "temporal-worker.service"
    assert systemd["state"] == "restarted"


def test_the_installed_binary_comes_from_the_build() -> None:
    install = TASKS["Install the worker binary"]["ansible.builtin.copy"]
    assert install["src"] == "{{ temporal_worker_build.stdout_lines[-1] }}"
    assert _render(install["dest"]) == "/usr/local/bin/tbhbdev-workflow-worker"
    assert install["remote_src"] is True


def test_the_specs_require_the_deployment_values() -> None:
    spec = _spec()
    assert {k for k, v in spec.items() if v["required"]} == set(FAKE)
    assert not ArgumentSpecValidator(spec).validate(FAKE).error_messages


@pytest.mark.parametrize("name", sorted(FAKE))
def test_the_specs_reject_a_missing_value(name: str) -> None:
    params = {k: v for k, v in FAKE.items() if k != name}
    assert name in str(ArgumentSpecValidator(_spec()).validate(params).error_messages)
