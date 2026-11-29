"""Check the CUE install role, its release pins, and its playbooks."""

import json
import re
import tomllib
from pathlib import Path

import pytest
import yaml

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "cue_cli"
REPO = ANSIBLE.parent.parent
CUE_PIN = REPO / "factory/cli/src/tbhbdev/cue-pin.json"
AGENT_PLAYBOOKS = ["agent-accounts.yml", "lab-hosts.yml", "lab-macos.yml"]
PLATFORMS = {"darwin_arm64", "linux_amd64", "linux_arm64"}


def _role_names(playbook: str) -> list[str]:
    plays = yaml.safe_load((ANSIBLE / "playbooks" / playbook).read_text("utf-8"))
    return [
        role if isinstance(role, str) else role["role"]
        for play in plays
        for role in play.get("roles", [])
    ]


@pytest.mark.parametrize("playbook", AGENT_PLAYBOOKS)
def test_agent_host_playbooks_install_cue_after_the_account(playbook: str) -> None:
    roles = _role_names(playbook)
    assert roles.index("cue_cli") > roles.index("agent_account")


def test_playbooks_that_install_codex_install_cue() -> None:
    codex = {
        path.name
        for path in (ANSIBLE / "playbooks").glob("*.yml")
        if "codex_cli" in _role_names(path.name) and path.name != "codex-cli.yml"
    }
    assert codex == set(AGENT_PLAYBOOKS)


def test_cue_is_pinned_at_every_platform() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text("utf-8"))
    assert defaults["cue_cli_version"] == "0.18.0"
    assert set(defaults["cue_cli_sha256"]) == PLATFORMS
    for digest in defaults["cue_cli_sha256"].values():
        assert re.fullmatch("[0-9a-f]{64}", digest)


def test_cue_role_matches_cli_pin() -> None:
    pin = json.loads(CUE_PIN.read_text("utf-8"))["cue"]
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text("utf-8"))
    assert defaults["cue_cli_version"] == pin["version"]
    assert defaults["cue_cli_sha256"] == {
        platform: asset["sha256"] for platform, asset in pin["platforms"].items()
    }


def test_mise_cue_matches_cli_pin() -> None:
    pin = json.loads(CUE_PIN.read_text("utf-8"))["cue"]
    mise = tomllib.loads((REPO / "mise.toml").read_text("utf-8"))
    assert mise["tools"]["cue"] == pin["version"]


def test_cue_installs_in_the_review_runtime_data_directory() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text("utf-8"))
    assert defaults["cue_cli_dir"].endswith(
        "/.local/share/tbhbdev/cue/{{ cue_cli_version }}"
    )
