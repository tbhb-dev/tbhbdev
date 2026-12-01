"""Check the CUE install role, its release pins, and its playbooks."""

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


def _locked_cue() -> dict[str, dict[str, str]]:
    lock = tomllib.loads((REPO / "mise.lock").read_text("utf-8"))
    (entry,) = lock["tools"]["cue"]
    return entry


def test_cue_role_matches_mise_pin() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text("utf-8"))
    locked = _locked_cue()
    assert defaults["cue_cli_version"] == locked["version"]
    assert defaults["cue_cli_sha256"] == {
        "darwin_arm64": locked["platforms.macos-arm64"]["checksum"].removeprefix(
            "sha256:"
        ),
        "linux_amd64": locked["platforms.linux-x64"]["checksum"].removeprefix(
            "sha256:"
        ),
        "linux_arm64": locked["platforms.linux-arm64"]["checksum"].removeprefix(
            "sha256:"
        ),
    }


def test_mise_cue_matches_the_lock() -> None:
    mise = tomllib.loads((REPO / "mise.toml").read_text("utf-8"))
    assert mise["tools"]["cue"] == _locked_cue()["version"]


def test_cue_installs_in_the_review_runtime_data_directory() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text("utf-8"))
    assert defaults["cue_cli_dir"].endswith(
        "/.local/share/tbhbdev/cue/{{ cue_cli_version }}"
    )
