"""Keep the deploy agent role rendering a config with a Compose file and check per component."""

import json
from pathlib import Path

import pytest
import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "deploy_agent"
LOADER = DataLoader()
ROLE_DEFAULTS = LOADER.load_from_file(
    str(ROLE / "defaults/main.yml"), trusted_as_template=True
)
ROLE_VARS = LOADER.load_from_file(str(ROLE / "vars/main.yml"), trusted_as_template=True)
MAIN = LOADER.load_from_file(str(ROLE / "tasks/main.yml"), trusted_as_template=True)
COMPONENTS = {
    "api": {"app": "api", "check": "http://api.dqt.example/v1/version"},
    "events": {"app": "events", "check": "http://events.dqt.example/version"},
    "frontend": {
        "app": "bff-web",
        "check": "http://factory.dqt.example/api/v1/version",
    },
}


def _render(name: str, **overrides: object) -> str:
    variables = {
        "ansible_managed": "managed",
        "deploy_agent_environment": "dqt",
        "deploy_agent_key": "a2V5",
        "deploy_agent_lock_url": "http://locks.example/dqt.json",
        "deploy_agent_components": COMPONENTS,
        **ROLE_DEFAULTS,
        **ROLE_VARS,
        **overrides,
    }
    text = (ROLE / "templates" / name).read_text()
    return str(
        Templar(loader=LOADER, variables=variables).template(trust_as_template(text))
    )


def test_the_config_has_compose_and_checks_for_every_component() -> None:
    config = json.loads(_render("config.json.j2"))
    assert config["environment"] == "dqt"
    assert config["key"] == "a2V5"
    assert config["lock_url"] == "http://locks.example/dqt.json"
    assert config["listen"] == ROLE_DEFAULTS["deploy_agent_listen"]
    assert config["compose"] == {
        name: f"{ROLE_VARS['deploy_agent_dir']}/compose/{name}.yaml"
        for name in COMPONENTS
    }
    assert config["checks"] == {
        name: component["check"]
        for name, component in COMPONENTS.items()
        if "check" in component
    }


def test_the_unit_runs_the_agent_on_the_config() -> None:
    unit = _render("tbhbdev-deploy.service.j2")
    assert (
        f"ExecStart={ROLE_VARS['deploy_agent_binary']} agent "
        f"{ROLE_VARS['deploy_agent_dir']}/config.json"
    ) in unit
    assert "Restart=on-failure" in unit


def test_a_component_without_a_check_is_refused_except_the_database() -> None:
    templar = Templar(
        loader=LOADER,
        variables={
            "deploy_agent_components": {**COMPONENTS, "web": {"app": "web"}},
        },
    )
    checks = MAIN[0]["ansible.builtin.assert"]["that"]
    assert not all(templar.evaluate_expression(check) for check in checks)
    templar = Templar(
        loader=LOADER,
        variables={"deploy_agent_components": {**COMPONENTS, "db": {"app": "db"}}},
    )
    assert all(templar.evaluate_expression(check) for check in checks)


@pytest.mark.parametrize("name", sorted(COMPONENTS))
def test_each_component_names_an_app_with_a_compose_file(name: str) -> None:
    app = COMPONENTS[name]["app"]
    assert (ANSIBLE.parent / "apps" / app / "compose.yaml").is_file()


def test_the_playbook_targets_the_deploy_agent_group() -> None:
    plays = yaml.safe_load((ANSIBLE / "playbooks/deploy-agent.yml").read_text())
    assert plays[0]["hosts"] == "deploy_agent"
    assert plays[0]["roles"] == ["deploy_agent"]
