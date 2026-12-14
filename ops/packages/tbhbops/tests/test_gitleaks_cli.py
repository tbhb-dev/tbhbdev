"""Check the gitleaks install role, its release pins, and its playbooks."""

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
ROLE = ANSIBLE / "roles" / "gitleaks_cli"
REPO = ANSIBLE.parent.parent
AGENT_PLAYBOOKS = [
    "agent-accounts.yml",
    "lab-hosts.yml",
    "lab-macos.yml",
    "pull-linux.yml",
    "pull-macos.yml",
]


def _role_names(playbook: str) -> list[str]:
    plays = yaml.safe_load((ANSIBLE / "playbooks" / playbook).read_text("utf-8"))
    return [
        role if isinstance(role, str) else role["role"]
        for play in plays
        for role in play.get("roles", [])
    ]


@pytest.mark.parametrize("playbook", AGENT_PLAYBOOKS)
def test_agent_host_playbooks_install_gitleaks_after_the_account(
    playbook: str,
) -> None:
    roles = _role_names(playbook)
    assert roles.index("gitleaks_cli") > roles.index("agent_account")


def test_playbooks_that_install_codex_install_gitleaks() -> None:
    codex = {
        path.name
        for path in (ANSIBLE / "playbooks").glob("*.yml")
        if "codex_cli" in _role_names(path.name) and path.name != "codex-cli.yml"
    }
    assert codex == set(AGENT_PLAYBOOKS)
    (macos_play,) = yaml.safe_load(
        (ANSIBLE / "playbooks" / "pull-macos.yml").read_text("utf-8")
    )
    assert (
        "gitleaks_cli_account | default('agent') == 'agent'"
        in macos_play["pre_tasks"][0]["ansible.builtin.assert"]["that"]
    )


def _locked_gitleaks() -> dict[str, dict[str, str]]:
    lock = tomllib.loads((REPO / "mise.lock").read_text("utf-8"))
    (entry,) = lock["tools"]["gitleaks"]
    return entry


def test_gitleaks_defaults_do_not_duplicate_mise_pin() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text("utf-8"))
    assert "gitleaks_cli_version" not in defaults
    assert "gitleaks_cli_sha256" not in defaults


def test_gitleaks_role_reads_mise_pin_and_lock() -> None:
    tasks_text = (ROLE / "tasks/main.yml").read_text("utf-8")
    assert "mise.toml" in tasks_text
    assert "mise.lock" in tasks_text
    locked = _locked_gitleaks()
    mise_text = (REPO / "mise.toml").read_text("utf-8")
    lock_text = (REPO / "mise.lock").read_text("utf-8")
    version_match = re.search(r'(?m)^gitleaks = "([0-9]+\.[0-9]+\.[0-9]+)"$', mise_text)
    assert version_match is not None
    assert version_match.group(1) == locked["version"]
    for lock_key in ("macos-arm64", "linux-x64", "linux-arm64"):
        checksum_match = re.search(
            rf'(?m)^\[tools\.gitleaks\."platforms\.{lock_key}"\]\nchecksum = "sha256:([0-9a-f]{{64}})"$',
            lock_text,
        )
        assert checksum_match is not None
        assert checksum_match.group(1) == locked[f"platforms.{lock_key}"][
            "checksum"
        ].removeprefix("sha256:")


def test_mise_gitleaks_matches_the_lock() -> None:
    mise = tomllib.loads((REPO / "mise.toml").read_text("utf-8"))
    assert mise["tools"]["gitleaks"] == _locked_gitleaks()["version"]


def test_gitleaks_installs_and_validates_resolution_under_the_account() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text("utf-8"))
    assert defaults["gitleaks_cli_dir"].endswith(
        "/.local/share/tbhbdev/gitleaks/{{ gitleaks_cli_version }}"
    )
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text("utf-8"))
    account_block = next(
        task
        for task in tasks
        if task.get("become_user") == "{{ gitleaks_cli_account }}"
    )
    assert account_block["become"] is True
    block_tasks = account_block["block"]
    assert any(
        task.get("ansible.builtin.file", {}).get("dest")
        == "{{ gitleaks_cli_home }}/.local/bin/gitleaks"
        and task["ansible.builtin.file"].get("state") == "link"
        for task in block_tasks
    )
    validation_tasks = [
        task
        for task in block_tasks
        if "ansible.builtin.command" in task
        and "shutil.which('gitleaks')"
        in " ".join(task["ansible.builtin.command"].get("argv", []))
    ]
    assert len(validation_tasks) == 1
    assert "version" in " ".join(validation_tasks[0]["ansible.builtin.command"]["argv"])
