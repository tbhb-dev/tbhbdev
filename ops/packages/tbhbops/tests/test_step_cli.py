"""Check the step install role, its release pin, and its playbook."""

import re
import tomllib
from pathlib import Path

import yaml

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "step_cli"
REPO = ANSIBLE.parent.parent
LOCK_KEYS = ("macos-arm64", "linux-x64", "linux-arm64")


def _locked_step() -> dict[str, dict[str, str]]:
    lock = tomllib.loads((REPO / "mise.lock").read_text("utf-8"))
    (entry,) = lock["tools"]["step"]
    return entry


def test_ops_playbook_installs_step_for_ops_without_become() -> None:
    (play,) = yaml.safe_load((ANSIBLE / "playbooks/ops-tbhbdev.yml").read_text("utf-8"))
    assert play["hosts"] == "operator_macs"
    assert "become" not in play
    assert "step_cli" in play["roles"]


def test_step_defaults_do_not_duplicate_mise_pin() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text("utf-8"))
    assert defaults["step_cli_account"] == "ops"
    assert "step_cli_version" not in defaults
    assert "step_cli_sha256" not in defaults


def test_step_role_reads_mise_pin_and_lock() -> None:
    tasks_text = (ROLE / "tasks/main.yml").read_text("utf-8")
    assert "mise.toml" in tasks_text
    assert "mise.lock" in tasks_text
    locked = _locked_step()
    mise_text = (REPO / "mise.toml").read_text("utf-8")
    lock_text = (REPO / "mise.lock").read_text("utf-8")
    version_match = re.search(r'(?m)^step = "([0-9]+\.[0-9]+\.[0-9]+)"$', mise_text)
    assert version_match is not None
    assert version_match.group(1) == locked["version"]
    for lock_key in LOCK_KEYS:
        platform = locked[f"platforms.{lock_key}"]
        checksum_match = re.search(
            rf'(?m)^\[tools\.step\."platforms\.{lock_key}"\]\nchecksum = "sha256:([0-9a-f]{{64}})"$',
            lock_text,
        )
        assert checksum_match is not None
        assert checksum_match.group(1) == platform["checksum"].removeprefix("sha256:")
        assert platform["url"].startswith(
            f"https://github.com/smallstep/cli/releases/download/v{locked['version']}/step_"
        )


def test_mise_step_matches_the_lock() -> None:
    mise = tomllib.loads((REPO / "mise.toml").read_text("utf-8"))
    assert mise["tools"]["step"] == _locked_step()["version"]


def test_step_role_refuses_root_and_tony_and_skips_become_for_its_own_account() -> None:
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text("utf-8"))
    checks = [t for t in tasks if "ansible.builtin.assert" in t]
    assert any(
        "step_cli_account not in ['root', 'tony']"
        in t["ansible.builtin.assert"]["that"]
        for t in checks
    )
    (install,) = [t for t in tasks if t["name"] == "Install for the account"]
    assert install["become"] == "{{ ansible_facts['user_id'] != step_cli_account }}"
    assert install["become_user"] == "{{ step_cli_account }}"
