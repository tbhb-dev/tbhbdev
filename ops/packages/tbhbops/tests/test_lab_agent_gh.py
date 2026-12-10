"""Keep the lab agent's GitHub tool pinned by sha256 and linked into its bin."""

from pathlib import Path

import yaml

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "lab_agent"


def _load(relative: str) -> object:
    return yaml.safe_load((ROLE / relative).read_text("utf-8"))


def _gh_tasks() -> dict[str, dict]:
    return {task["name"]: task for task in _load("tasks/gh.yml")}


def test_main_includes_the_gh_tasks_after_the_profile() -> None:
    includes = [
        task["ansible.builtin.include_tasks"]
        for task in _load("tasks/main.yml")
        if "ansible.builtin.include_tasks" in task
    ]
    assert includes.index("gh.yml") > includes.index("profile.yml")


def test_the_archive_downloads_only_with_the_pinned_sha256() -> None:
    download = _gh_tasks()["gh | Download the pinned release archive"]
    get_url = download["ansible.builtin.get_url"]
    assert get_url["checksum"] == "sha256:{{ lab_gh_sha256 }}"
    assert "{{ lab_gh_version }}" in get_url["url"]
    assert get_url["dest"] == "{{ lab_agent_gh_dir }}/{{ lab_agent_gh_archive_name }}"


def test_the_pins_have_no_default_and_are_required() -> None:
    defaults = _load("defaults/main.yml")
    assert "lab_gh_version" not in defaults
    assert "lab_gh_sha256" not in defaults
    options = _load("meta/argument_specs.yml")["argument_specs"]["main"]["options"]
    for name in ("lab_gh_version", "lab_gh_sha256"):
        assert options[name]["required"] is True
    assert options["lab_gh_sha256"]["type"] == "str"
    assert "lab_gh_dir" in options


def test_the_agent_bin_links_to_the_pinned_binary() -> None:
    tasks = _gh_tasks()
    link = tasks["gh | Link gh from the agent's local bin"]["ansible.builtin.file"]
    assert link["src"] == "{{ lab_agent_gh_dir }}/gh"
    assert link["dest"] == "{{ lab_agent_gh_bin_dir }}/gh"
    assert link["state"] == "link"
    assert link["owner"] == "agent"
    version = tasks["gh | Read the unpacked version"]
    assert version["register"] == "lab_agent_gh_reported"
    check = tasks["gh | Require the pinned version"]["ansible.builtin.assert"]
    assert "lab_agent_gh_reported.stdout" in check["that"]
    assert "lab_gh_version" in check["that"]
    # A check run skips the unpack, so there is no version output to assert on.
    assert version["when"] == "not ansible_check_mode"
    assert tasks["gh | Require the pinned version"]["when"] == "not ansible_check_mode"


def test_molecule_verifies_gh_in_the_pinned_directory() -> None:
    verify = (ROLE / "molecule/default/verify.yml").read_text("utf-8")
    assert "{{ lab_gh_dir }}/gh" in verify
    assert "--version" in verify
    molecule = _load("molecule/default/molecule.yml")
    pins = molecule["provisioner"]["inventory"]["group_vars"]["all"]
    assert {"lab_gh_version", "lab_gh_sha256", "lab_gh_dir"} <= set(pins)
