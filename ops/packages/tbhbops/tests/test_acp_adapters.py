"""Check the codex_acp and claude_agent_acp install roles, playbooks, and Renovate pins."""

import base64
import json
import re
from pathlib import Path

import pytest
import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
REPO = ANSIBLE.parent.parent
AGENT_PLAYBOOKS = (
    "agent-accounts.yml",
    "lab-hosts.yml",
    "lab-macos.yml",
    "pull-linux.yml",
    "pull-macos.yml",
)
ADAPTERS = (
    ("codex_acp", "@agentclientprotocol/codex-acp", "codex-acp"),
    ("claude_agent_acp", "@agentclientprotocol/claude-agent-acp", "claude-agent-acp"),
)
_JSON5_TOKENS = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.DOTALL)


def _parse_json5(source: str) -> dict[str, object]:
    """Parse the JSON5 subset used by renovate.json5 without altering strings."""
    stripped = _JSON5_TOKENS.sub(
        lambda match: match[0] if match[0].startswith('"') else "", source
    )
    parts = re.split(r'("(?:\\.|[^"\\])*")', stripped)
    for index in range(0, len(parts), 2):
        parts[index] = re.sub(r"([A-Za-z_$][\w$]*)\s*:", r'"\1":', parts[index])
        parts[index] = re.sub(r",\s*([}\]])", r"\1", parts[index])
    return json.loads("".join(parts))


def _role_names(playbook: str) -> list[str]:
    plays = yaml.safe_load((ANSIBLE / "playbooks" / playbook).read_text("utf-8"))
    return [
        role if isinstance(role, str) else role["role"]
        for play in plays
        for role in play.get("roles", [])
    ]


@pytest.mark.parametrize("role_name,package,binary", ADAPTERS)
def test_adapter_defaults_and_tasks_pin_version_and_integrity(
    role_name: str, package: str, binary: str
) -> None:
    role_dir = ANSIBLE / "roles" / role_name
    defaults = yaml.safe_load((role_dir / "defaults/main.yml").read_text("utf-8"))
    assert defaults[f"{role_name}_account"] == "agent"
    assert defaults[f"{role_name}_package"] == package
    assert re.fullmatch(r"\d+\.\d+\.\d+", str(defaults[f"{role_name}_version"]))
    assert re.fullmatch(
        r"sha512-[A-Za-z0-9+/]{86}==", defaults[f"{role_name}_integrity"]
    )
    raw_digest = base64.b64decode(
        defaults[f"{role_name}_integrity"].removeprefix("sha512-"), validate=True
    )
    assert len(raw_digest) == 64
    tarball_url = Templar(loader=DataLoader(), variables=defaults).template(
        trust_as_template(defaults[f"{role_name}_tarball_url"])
    )
    assert (
        tarball_url
        == f"https://registry.npmjs.org/{package}/-/{binary}-{defaults[f'{role_name}_version']}.tgz"
    )
    assert (
        f"/.local/share/{binary}/{{{{ {role_name}_version }}}}"
        in defaults[f"{role_name}_dir"]
    )
    assert defaults[f"{role_name}_binary"].endswith(f"/node_modules/.bin/{binary}")

    tasks_text = (role_dir / "tasks/main.yml").read_text("utf-8")
    assert f"{role_name}_account not in ['root', 'tony']" in tasks_text
    assert "ansible.builtin.apt:" in tasks_text
    assert "[nodejs, npm]" in tasks_text
    assert "community.general.homebrew:" in tasks_text
    assert "ansible_check_mode" in tasks_text
    assert tasks_text.count(f"register: {role_name}_npm\n") == 1
    assert f"register: {role_name}_npm_after\n" in tasks_text
    assert 'checksum: "sha512:' in tasks_text
    assert "--ignore-scripts" in tasks_text
    assert "--version" in tasks_text
    assert f".local/bin/{binary}" in tasks_text


@pytest.mark.parametrize("playbook", AGENT_PLAYBOOKS)
def test_agent_playbooks_install_adapters_after_account(playbook: str) -> None:
    roles = _role_names(playbook)
    account_index = roles.index("agent_account")
    for role_name, _, _ in ADAPTERS:
        assert roles.index(role_name) > account_index


def test_playbooks_that_install_codex_install_adapters() -> None:
    codex_playbooks = {
        path.name
        for path in (ANSIBLE / "playbooks").glob("*.yml")
        if "codex_cli" in _role_names(path.name) and path.name != "codex-cli.yml"
    }
    assert codex_playbooks == set(AGENT_PLAYBOOKS)


def test_pull_macos_guards_adapter_accounts() -> None:
    (play,) = yaml.safe_load((ANSIBLE / "playbooks/pull-macos.yml").read_text("utf-8"))
    assertions = play["pre_tasks"][0]["ansible.builtin.assert"]["that"]
    for role_name, _, _ in ADAPTERS:
        assert f"{role_name}_account | default('agent') == 'agent'" in assertions


@pytest.mark.parametrize("role_name,package,binary", ADAPTERS)
def test_molecule_and_renovate_cover_adapter(
    role_name: str, package: str, binary: str
) -> None:
    molecule_dir = ANSIBLE / "roles" / role_name / "molecule/default"
    for filename in ("molecule.yml", "prepare.yml", "converge.yml", "verify.yml"):
        assert (molecule_dir / filename).is_file()
    verify_text = (molecule_dir / "verify.yml").read_text("utf-8")
    assert "--help" in verify_text
    assert f".local/bin/{binary}" in verify_text
    assert f"stat.lnk_target == {role_name}_binary" in verify_text
    assert f"stat.lnk_source == {role_name}_binary" not in verify_text

    readme_text = (ANSIBLE / "roles" / role_name / "README.md").read_text("utf-8")
    assert f"node_modules/.bin/{binary}" in readme_text
    assert "older version directory" not in readme_text

    dockerfile = (ANSIBLE / "molecule/image/Dockerfile").read_text("utf-8")
    assert f"FROM base AS {role_name}" in dockerfile

    defaults_text = (ANSIBLE / "roles" / role_name / "defaults/main.yml").read_text(
        "utf-8"
    )
    defaults = yaml.safe_load(defaults_text)
    version = str(defaults[f"{role_name}_version"])
    assert f"{package}@{version}" not in defaults_text


@pytest.mark.parametrize(
    "role_name,package",
    [(role_name, package) for role_name, package, _ in ADAPTERS],
)
def test_renovate_custom_managers_extract_live_adapter_pins(
    role_name: str, package: str
) -> None:
    config = _parse_json5((REPO / "renovate.json5").read_text("utf-8"))
    managers = config["customManagers"]
    assert isinstance(managers, list)
    matched = [m for m in managers if m.get("depNameTemplate") == package]
    assert len(matched) == 1
    (manager,) = matched
    assert manager["customType"] == "regex"
    assert manager["datasourceTemplate"] == "npm"

    file_pattern = manager["managerFilePatterns"][0]
    assert file_pattern.startswith("/") and file_pattern.endswith("/")
    file_regex = re.compile(file_pattern[1:-1])
    assert file_regex.search(f"ops/ansible/roles/{role_name}/defaults/main.yml")
    assert file_regex.search("ops/ansible/roles/other/defaults/main.yml") is None

    defaults_text = (ANSIBLE / "roles" / role_name / "defaults/main.yml").read_text(
        "utf-8"
    )
    version = str(yaml.safe_load(defaults_text)[f"{role_name}_version"])
    pattern = re.compile(manager["matchStrings"][0].replace("(?<", "(?P<"))
    assert [match["currentValue"] for match in pattern.finditer(defaults_text)] == [
        version
    ]
    assert pattern.search(f"# {role_name}_version: 9.9.9\n") is None


@pytest.mark.parametrize("role_name,package,binary", ADAPTERS)
def test_argument_spec_leaves_the_pinned_version_to_defaults(
    role_name: str, package: str, binary: str
) -> None:
    spec = ANSIBLE / "roles" / role_name / "meta/argument_specs.yml"
    options = yaml.safe_load(spec.read_text("utf-8"))["argument_specs"]["main"][
        "options"
    ]
    assert "default" not in options[f"{role_name}_version"]
    assert options[f"{role_name}_package"]["default"] == package
