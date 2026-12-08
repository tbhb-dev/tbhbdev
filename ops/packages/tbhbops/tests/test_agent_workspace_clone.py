"""Check that the clone mode comes from its own key, not from `public`."""

import subprocess
from pathlib import Path

import pytest
import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ROOT = next(path for path in Path(__file__).parents if (path / "ansible").is_dir())
ROLE = ROOT / "ansible/roles/agent_workspace"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text(encoding="utf-8"))
MAIN = yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))
CLONE = yaml.safe_load((ROLE / "tasks/clone.yml").read_text(encoding="utf-8"))
TBHBDEV = yaml.safe_load((ROLE / "tasks/tbhbdev.yml").read_text(encoding="utf-8"))
OPS = {"name": "tbhb-dev/ops", "public": True}
TOOLS = {"name": "tbhb-dev/tools", "public": True, "anonymous": True}


def _templar(repo: dict[str, object], **variables: object) -> Templar:
    return Templar(
        loader=DataLoader(),
        variables=DEFAULTS | {"agent_workspace_repo": repo} | variables,
    )


def _clone_mode(repo: dict[str, object]) -> str:
    [task] = [t for t in CLONE if "ansible.builtin.command" in t]
    argv = task["ansible.builtin.command"]["argv"]
    return _templar(repo).template(trust_as_template(argv[-1]))


def _maintained(repo: dict[str, object], private_clones: bool) -> bool:
    [include] = [
        t
        for t in MAIN[-2]["block"]
        if t.get("ansible.builtin.include_tasks") == "clone.yml"
    ]
    templar = _templar(repo, agent_workspace_private_clones=private_clones)
    return all(
        templar.evaluate_conditional(trust_as_template(condition))
        for condition in include["when"]
    )


def test_ops_entry_renders_authenticated_clone() -> None:
    assert _clone_mode(OPS) == "false"


def test_anonymous_key_renders_anonymous_clone() -> None:
    assert _clone_mode(TOOLS) == "true"


@pytest.mark.parametrize(
    ("repo", "private_clones", "expected"),
    [(OPS, False, False), (OPS, True, True), (TOOLS, False, True)],
)
def test_public_entry_is_skipped_without_private_clones(
    repo: dict[str, object], private_clones: bool, expected: bool
) -> None:
    assert _maintained(repo, private_clones) is expected


def test_agent_workspace_tools_uses_monorepo_cli() -> None:
    assert (
        DEFAULTS["agent_workspace_tools"]
        == "{{ agent_workspace_root }}/github.com/tbhb-dev/tbhbdev"
    )
    show_cmd = next(
        t["ansible.builtin.command"]["argv"]
        for t in TBHBDEV
        if "ansible.builtin.command" in t
        and "show" in t["ansible.builtin.command"]["argv"]
    )
    assert any("factory/cli/pyproject.toml" in str(arg) for arg in show_cmd)
    install_cmd = next(
        t["ansible.builtin.command"]["argv"]
        for t in TBHBDEV
        if "ansible.builtin.command" in t
        and "install" in t["ansible.builtin.command"]["argv"]
    )
    assert any("#subdirectory=factory/cli" in str(arg) for arg in install_cmd)


def test_clone_script_repoints_existing_remote_to_repo_url(tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    clone = tmp_path / "clone"
    home = tmp_path / "home"
    home.mkdir()
    subprocess.run(
        ["git", "init", "--quiet", "--bare", "--initial-branch=main", str(remote)],
        check=True,
    )
    subprocess.run(
        ["git", "clone", "--quiet", str(remote), str(seed)],
        check=True,
    )
    subprocess.run(["git", "-C", str(seed), "config", "user.name", "Test"], check=True)
    subprocess.run(
        ["git", "-C", str(seed), "config", "user.email", "test@example.invalid"],
        check=True,
    )
    (seed / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "README.md"], check=True)
    subprocess.run(
        ["git", "-C", str(seed), "commit", "--quiet", "-m", "init"], check=True
    )
    subprocess.run(
        ["git", "-C", str(seed), "push", "--quiet", "origin", "main"], check=True
    )
    subprocess.run(["git", "clone", "--quiet", str(remote), str(clone)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(clone),
            "remote",
            "set-url",
            "origin",
            "https://unused.example.invalid/old.git",
        ],
        check=True,
    )
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "HOME": str(home),
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": f"url.{remote}.insteadOf",
        "GIT_CONFIG_VALUE_0": "https://github.com/tbhb-dev/tbhbdev.git",
    }
    script = str(ROLE / "files" / "clone.sh")
    first = subprocess.run(
        ["/bin/bash", script, "tbhb-dev/tbhbdev", str(clone), "true"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert first.stdout.strip() == "changed"
    origin = subprocess.run(
        ["git", "-C", str(clone), "config", "--get", "remote.origin.url"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert origin.stdout.strip() == "https://github.com/tbhb-dev/tbhbdev.git"

    second = subprocess.run(
        ["/bin/bash", script, "tbhb-dev/tbhbdev", str(clone), "true"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert second.stdout.strip() == "ok"
