"""Check the command environment for the registry role and proof playbook."""

from pathlib import Path
from typing import Any

import pytest
import yaml

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles" / "registry").is_dir()
)
ROLE = ANSIBLE / "roles" / "registry"
PROOF = ANSIBLE / "playbooks" / "registry-proof.yml"


@pytest.mark.parametrize(
    ("task_file", "name"),
    [
        ("tasks/main.yml", "Issue the first certificate"),
        ("tasks/main.yml", "Start the Compose project"),
        ("handlers/main.yml", "Restart the registry"),
    ],
)
def test_docker_commands_search_usr_local_bin_first(task_file: str, name: str) -> None:
    tasks = yaml.safe_load((ROLE / task_file).read_text())
    (task,) = (task for task in tasks if task["name"] == name)
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert task["environment"] == "{{ registry_path_env }}"
    assert defaults["registry_path_env"]["PATH"].split(":")[0] == "/usr/local/bin"


def _iter_tasks_with_env(
    tasks: list[dict[str, Any]], inherited_env: Any
) -> list[tuple[dict[str, Any], Any]]:
    result: list[tuple[dict[str, Any], Any]] = []
    for task in tasks:
        env = task.get("environment", inherited_env)
        if any(section in task for section in ("block", "rescue", "always")):
            for section in ("block", "rescue", "always"):
                if section in task:
                    result.extend(_iter_tasks_with_env(task[section], env))
        else:
            result.append((task, env))
    return result


def _runs_docker(task: dict[str, Any]) -> bool:
    for key in ("ansible.builtin.command", "command", "ansible.builtin.shell", "shell"):
        if key not in task:
            continue
        cmd = task[key]
        if isinstance(cmd, dict):
            argv = cmd.get("argv", [])
            if argv and argv[0] == "docker":
                return True
            if "docker" in str(cmd.get("cmd", "")).split():
                return True
        elif isinstance(cmd, str) and "docker" in cmd.split():
            return True
    return False


def test_proof_play_docker_commands_search_usr_local_bin_first() -> None:
    (play,) = yaml.safe_load(PROOF.read_text())
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    play_vars = play.get("vars", {})
    docker_tasks = [
        (task, env)
        for task, env in _iter_tasks_with_env(play["tasks"], play.get("environment"))
        if _runs_docker(task)
    ]
    assert docker_tasks
    for task, env in docker_tasks:
        if env == "{{ registry_path_env }}":
            env = play_vars.get("registry_path_env")
        assert isinstance(env, dict), f"{task['name']} is missing environment"
        assert env == defaults["registry_path_env"], task["name"]
        assert env["PATH"].split(":")[0] == "/usr/local/bin", task["name"]


def test_etc_hosts_task_omits_unsupported_follow_option() -> None:
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    (task,) = (t for t in tasks if "/etc/hosts" in str(t))
    hosts = task["ansible.builtin.lineinfile"]
    assert "follow" not in hosts
