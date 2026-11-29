"""Check that the clone mode comes from its own key, not from `public`."""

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
