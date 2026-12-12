"""Render the agent account's git config and check the tbhb-dev credential helper."""

import os
import shlex
import subprocess
from pathlib import Path

import jinja2
import pytest
import yaml

ROOT = next(path for path in Path(__file__).parents if (path / "ansible").is_dir())
ROLE = ROOT / "ansible/roles/agent_account"
HELPER_SCRIPT = ROLE / "files/git-credential-helper.sh"
CONFIG_TEMPLATE = ROLE / "templates/git-config.j2"
MAIN_TASKS = yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))
GIT_TASKS = next(
    task["block"]
    for task in MAIN_TASKS
    if task["name"] == "Configure git for private tbhb-dev repositories"
)
README = (ROLE / "README.md").read_text(encoding="utf-8")


def install(home: Path, token: str | None) -> dict[str, str]:
    """Lay out the role's git files under HOME and return a git environment."""
    directory = home / ".config/git"
    directory.mkdir(parents=True)
    helper = directory / "tbhb-dev-credential-helper"
    helper.write_text(HELPER_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    helper.chmod(0o700)
    environment = jinja2.Environment(
        trim_blocks=True, keep_trailing_newline=True, undefined=jinja2.StrictUndefined
    )
    environment.filters["quote"] = shlex.quote
    template = environment.from_string(CONFIG_TEMPLATE.read_text(encoding="utf-8"))
    (directory / "config").write_text(
        template.render(agent_account_home=str(home)), encoding="utf-8"
    )
    if token is not None:
        (directory / "tbhb-dev-token").write_text(token, encoding="utf-8")
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "/bin/false",
    }


def fill(env: dict[str, str], path: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "credential", "fill"],
        input=f"protocol=https\nhost=github.com\npath={path}\n\n",
        text=True,
        capture_output=True,
        check=False,
        env=env,
    )


@pytest.mark.parametrize("path", ["tbhb-dev/tbhb_rules_go.git", "tbhb-dev/awrel.git"])
def test_git_supplies_the_read_token_for_tbhb_dev_repositories(
    tmp_path: Path, path: str
) -> None:
    env = install(tmp_path, "example-read-token\n")
    result = fill(env, path)
    assert result.returncode == 0, result.stderr
    assert "username=x-access-token\n" in result.stdout
    assert "password=example-read-token\n" in result.stdout


@pytest.mark.parametrize("path", ["other-org/repo.git", "tbhb-dev-fork/repo.git"])
def test_git_withholds_the_token_from_other_repositories(
    tmp_path: Path, path: str
) -> None:
    env = install(tmp_path, "example-read-token\n")
    result = fill(env, path)
    assert result.returncode != 0
    assert "example-read-token" not in result.stdout


@pytest.mark.parametrize("token", [None, "", "\n"])
def test_helper_stays_silent_without_a_token(tmp_path: Path, token: str | None) -> None:
    env = install(tmp_path, token)
    helper = tmp_path / ".config/git/tbhb-dev-credential-helper"
    quiet = subprocess.run(
        [str(helper), "get"],
        input="host=github.com\n\n",
        text=True,
        capture_output=True,
        check=False,
    )
    assert (quiet.returncode, quiet.stdout) == (0, "")
    assert fill(env, "tbhb-dev/awrel.git").returncode != 0


def test_helper_ignores_store_and_erase(tmp_path: Path) -> None:
    install(tmp_path, "example-read-token\n")
    helper = tmp_path / ".config/git/tbhb-dev-credential-helper"
    for action in ("store", "erase"):
        done = subprocess.run(
            [str(helper), action],
            input="host=github.com\nusername=x\npassword=y\n\n",
            text=True,
            capture_output=True,
            check=False,
        )
        assert (done.returncode, done.stdout) == (0, "")


def test_tasks_install_the_helper_and_config_with_private_modes() -> None:
    by_dest = {
        task[module]["dest"]: task[module]
        for task in GIT_TASKS
        for module in ("ansible.builtin.copy", "ansible.builtin.template")
        if module in task
    }
    base = "{{ agent_account_home }}/.config/git"
    assert by_dest[f"{base}/tbhb-dev-credential-helper"]["src"] == HELPER_SCRIPT.name
    assert by_dest[f"{base}/tbhb-dev-credential-helper"]["mode"] == "0700"
    assert by_dest[f"{base}/config"]["src"] == CONFIG_TEMPLATE.name
    assert by_dest[f"{base}/config"]["mode"] == "0600"
    directory = next(
        task["ansible.builtin.file"]
        for task in GIT_TASKS
        if task.get("ansible.builtin.file", {}).get("path") == base
    )
    assert (directory["state"], directory["mode"], directory["follow"]) == (
        "directory",
        "0700",
        False,
    )


def test_readme_names_the_token_file() -> None:
    assert "`~/.config/git/tbhb-dev-token`" in README
