"""Check the command environment for the registry role."""

from pathlib import Path

import pytest
import yaml

ROLE = next(
    path / "ansible" / "roles" / "registry"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles" / "registry").is_dir()
)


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
