"""Check the role writes the account's mise settings file with the trusted root."""

import tomllib
from pathlib import Path

import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ROOT = next(path for path in Path(__file__).parents if (path / "ansible").is_dir())
ROLE = ROOT / "ansible/roles/agent_workspace"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text(encoding="utf-8"))
VARS = yaml.safe_load((ROLE / "vars/main.yml").read_text(encoding="utf-8"))
MAIN = yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))
MAINTAIN = next(t for t in MAIN if t.get("name") == "Maintain the agent workspace")


def _settings_task() -> dict[str, object]:
    [task] = [
        t
        for t in MAINTAIN["block"]
        if t.get("ansible.builtin.copy", {}).get("dest", "").endswith("settings.toml")
    ]
    return task["ansible.builtin.copy"]


def _render(value: str, home: str) -> str:
    variables = DEFAULTS | VARS | {"agent_workspace_home": home}
    templar = Templar(loader=DataLoader(), variables=variables)
    while "{{" in value:
        value = templar.template(trust_as_template(value))
    return value


def test_settings_file_trusts_the_clones_root_for_the_account() -> None:
    copy = _settings_task()
    assert _render(copy["dest"], "/home/example") == (
        "/home/example/.config/mise/settings.toml"
    )
    settings = tomllib.loads(_render(copy["content"], "/home/example"))
    assert settings == {"trusted_config_paths": ["/home/example/Code"]}


def test_settings_file_is_private_to_the_account() -> None:
    copy = _settings_task()
    assert copy["mode"] == "0600"
    assert copy["owner"] == "{{ agent_workspace_user }}"
