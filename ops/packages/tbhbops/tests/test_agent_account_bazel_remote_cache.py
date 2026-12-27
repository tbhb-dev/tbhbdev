"""Render the agent account's Bazel settings and check the remote cache helper."""

import json
import plistlib
import shlex
import subprocess
from pathlib import Path

import jinja2
import pytest
import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ROOT = next(path for path in Path(__file__).parents if (path / "ansible").is_dir())
ROLE = ROOT / "ansible/roles/agent_account"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text(encoding="utf-8"))
ARGUMENT_SPECS = yaml.safe_load(
    (ROLE / "meta/argument_specs.yml").read_text(encoding="utf-8")
)
BAZEL_TASKS = next(
    task["block"]
    for task in yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))
    if task["name"] == "Configure Bazel for the agent"
)
TEMPLATE = ROLE / "templates/bazelrc.j2"
SERVICE_TEMPLATE = ROLE / "templates/cache-forwarder.service.j2"
PLIST_TEMPLATE = ROLE / "templates/dev.tbhb.agent.bazel-cache-forwarder.plist.j2"
FORWARDER_TASKS = yaml.safe_load(
    (ROLE / "tasks/cache-forwarder.yml").read_text(encoding="utf-8")
)
MAIN_TASKS = yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))
HELPER_SCRIPT = ROLE / "files/credential-helper.sh"
# The role has no address of its own, so the tests set one, as inventory does.
URL = {"agent_account_bazel_remote_cache_url": "https://cache.example.com"}

BASE_BAZELRC = (
    "# Managed by Ansible (agent_account).\n"
    "build --local_resources=cpu=HOST_CPUS*.25\n"
    "build --local_resources=memory=HOST_RAM*.25\n"
    "build --jobs=HOST_CPUS*.25\n"
    "startup --host_jvm_args=-Xmx3g\n"
    "startup --max_idle_secs=900\n"
    "build --disk_cache={home}/.cache/bazel-disk\n"
    "build --experimental_disk_cache_gc_max_size=50G\n"
    "build --experimental_disk_cache_gc_max_age=7d\n"
    "common --repo_env=GIT_CONFIG_GLOBAL\n"
)


def render(template_path: Path = TEMPLATE, /, **variables: object) -> str:
    # Ansible's template module trims block newlines and keeps the trailing one.
    environment = jinja2.Environment(
        trim_blocks=True,
        keep_trailing_newline=True,
        undefined=jinja2.StrictUndefined,
    )
    environment.filters["quote"] = shlex.quote
    template = environment.from_string(template_path.read_text(encoding="utf-8"))
    merged = {"ansible_facts": {"system": "Linux"}} | DEFAULTS | URL | variables
    templar = Templar(loader=DataLoader(), variables=merged)
    for name in (
        "agent_account_bazel_remote_cache_host",
        "agent_account_bazel_remote_cache_port",
        "agent_account_bazel_remote_proxy_socket",
        "agent_account_bazel_remote_proxy_socat",
    ):
        merged[name] = templar.template(trust_as_template(merged[name]))
    return template.render(merged)


@pytest.mark.parametrize("system", ["Darwin", "Linux"])
@pytest.mark.parametrize(
    ("address", "registered", "expected"),
    [
        (URL, {"stat": {"exists": True}}, True),
        (URL, {"stat": {"exists": False}}, False),
        (URL, None, False),
        ({}, {"stat": {"exists": True}}, False),
    ],
)
def test_remote_cache_defaults_to_on_for_hosts_with_an_address_and_the_token_file(
    system: str, address: dict[str, str], registered: object, expected: bool
) -> None:
    variables = DEFAULTS | address | {"ansible_facts": {"system": system}}
    if registered is not None:
        variables["agent_account_bazel_token_file"] = registered
    templar = Templar(loader=DataLoader(), variables=variables)
    condition = DEFAULTS["agent_account_bazel_remote_cache"]
    assert templar.template(trust_as_template(condition)) is expected
    option = ARGUMENT_SPECS["argument_specs"]["main"]["options"][
        "agent_account_bazel_remote_cache"
    ]
    assert option["type"] == "bool"
    assert "default" not in option
    assert "~/.config/bazel-cache/token" in option["description"]


def test_token_file_is_looked_up_before_the_default_is_read() -> None:
    names = [task["name"] for task in MAIN_TASKS]
    lookup = names.index("Look for the remote cache token")
    assert lookup < names.index("Configure Bazel for the agent")
    task = MAIN_TASKS[lookup]
    assert task["register"] == "agent_account_bazel_token_file"
    assert task["ansible.builtin.stat"]["path"] == (
        "{{ agent_account_home }}/.config/bazel-cache/token"
    )
    assert "when" not in task


def test_bazelrc_with_remote_cache_off_is_unchanged() -> None:
    rendered = render(
        agent_account_home="/home/agent",
        agent_account_bazel_remote_cache=False,
    )
    assert rendered == BASE_BAZELRC.format(home="/home/agent")
    assert "remote_cache" not in rendered


@pytest.mark.parametrize("home", ["/home/agent", "/Users/agent"])
def test_bazelrc_with_remote_cache_on_renders_read_only_block(home: str) -> None:
    rendered = render(
        agent_account_home=home,
        agent_account_bazel_remote_cache=True,
    )
    expected_block = (
        "common --remote_cache=https://cache.example.com\n"
        f"common --credential_helper=cache.example.com={home}/.config/bazel-cache/credential-helper\n"
        f"common --remote_proxy=unix:{home}/.config/bazel-cache/proxy.sock\n"
        "common --noremote_upload_local_results\n"
        "common:ci --noremote_upload_local_results\n"
        "common --remote_timeout=10\n"
        "common --remote_retries=0\n"
    )
    assert rendered == BASE_BAZELRC.format(home=home) + expected_block


def test_bazel_tasks_install_credential_helper_when_enabled() -> None:
    dir_tasks = [
        task
        for task in BAZEL_TASKS
        if task.get("ansible.builtin.file", {}).get("path")
        == "{{ agent_account_home }}/.config/bazel-cache"
    ]
    assert len(dir_tasks) == 1
    dir_task = dir_tasks[0]
    assert dir_task["ansible.builtin.file"]["state"] == "directory"
    assert dir_task["ansible.builtin.file"]["owner"] == "24368"
    assert (
        dir_task["ansible.builtin.file"]["group"]
        == "{{ '24368' if agent_account_primary_group == 'agent' else '33835' }}"
    )
    assert dir_task["ansible.builtin.file"]["mode"] == "0700"
    assert dir_task["ansible.builtin.file"]["follow"] is False

    copy_tasks = [
        task
        for task in BAZEL_TASKS
        if task.get("ansible.builtin.copy", {}).get("dest")
        == "{{ agent_account_home }}/.config/bazel-cache/credential-helper"
    ]
    assert len(copy_tasks) == 1
    copy_task = copy_tasks[0]
    assert copy_task["ansible.builtin.copy"]["src"] == HELPER_SCRIPT.name
    assert copy_task["ansible.builtin.copy"]["owner"] == "24368"
    assert (
        copy_task["ansible.builtin.copy"]["group"]
        == "{{ '24368' if agent_account_primary_group == 'agent' else '33835' }}"
    )
    assert copy_task["ansible.builtin.copy"]["mode"] == "0700"

    for task in (dir_task, copy_task):
        condition = task["when"]
        off_templar = Templar(
            loader=DataLoader(),
            variables=DEFAULTS | {"agent_account_bazel_remote_cache": False},
        )
        on_templar = Templar(
            loader=DataLoader(),
            variables=DEFAULTS | {"agent_account_bazel_remote_cache": True},
        )
        assert not off_templar.evaluate_conditional(trust_as_template(condition))
        assert on_templar.evaluate_conditional(trust_as_template(condition))


def test_linux_forwarder_unit_relays_one_socket_to_the_cache_port() -> None:
    rendered = render(
        SERVICE_TEMPLATE,
        agent_account_home="/home/agent",
        ansible_facts={"system": "Linux"},
    )
    exec_start = next(
        line for line in rendered.splitlines() if line.startswith("ExecStart=")
    )
    assert shlex.split(exec_start.removeprefix("ExecStart=")) == [
        "/usr/bin/socat",
        "UNIX-LISTEN:/home/agent/.config/bazel-cache/proxy.sock,fork,mode=600,unlink-early",
        "TCP:cache.example.com:443",
    ]
    assert "Restart=always" in rendered
    assert "WantedBy=default.target" in rendered


def test_macos_forwarder_daemon_runs_as_agent_and_stays_up() -> None:
    rendered = render(
        PLIST_TEMPLATE,
        agent_account_home="/Users/agent",
        ansible_facts={"system": "Darwin"},
    )
    plist = plistlib.loads(rendered.encode())
    assert plist["Label"] == "dev.tbhb.agent.bazel-cache-forwarder"
    assert plist["UserName"] == "agent"
    assert plist["KeepAlive"] is True
    assert plist["ProgramArguments"] == [
        "/opt/homebrew/bin/socat",
        "UNIX-LISTEN:/Users/agent/.config/bazel-cache/proxy.sock,fork,mode=600,unlink-early",
        "TCP:cache.example.com:443",
    ]


def test_another_cache_address_reaches_every_file() -> None:
    settings = {
        "agent_account_home": "/home/agent",
        "agent_account_bazel_remote_cache": True,
        "agent_account_bazel_remote_cache_url": "http://cache.example.internal:8480",
    }
    bazelrc = render(**settings)
    assert "common --remote_cache=http://cache.example.internal:8480\n" in bazelrc
    assert "--credential_helper=cache.example.internal=/home/agent/" in bazelrc
    for template in (SERVICE_TEMPLATE, PLIST_TEMPLATE):
        assert "TCP:cache.example.internal:8480" in render(template, **settings)
    for path in (TEMPLATE, SERVICE_TEMPLATE, PLIST_TEMPLATE):
        assert "cache.example.com" not in render(path, **settings)


def test_forwarder_tasks_run_only_with_the_remote_cache() -> None:
    include = next(
        task
        for task in MAIN_TASKS
        if task.get("ansible.builtin.include_tasks") == "cache-forwarder.yml"
    )
    assert "agent_account_bazel_remote_cache" in include["when"]
    installed = [
        task["ansible.builtin.template"]["src"]
        for block in FORWARDER_TASKS
        for task in block.get("block", [])
        if "ansible.builtin.template" in task
    ]
    assert installed == ["cache-forwarder.service.j2"]
    assert any(
        task.get("vars", {}).get("launch_daemon_label")
        == "dev.tbhb.agent.bazel-cache-forwarder"
        for task in FORWARDER_TASKS
    )


def test_bazelrc_is_written_after_the_forwarder_is_installed() -> None:
    names = [task["name"] for task in MAIN_TASKS]
    forwarder = names.index("Forward the Bazel remote cache socket into the sandbox")
    settings = names.index("Write the agent's Bazel settings")
    assert forwarder < settings
    # A changed forwarder restarts before the settings name its new address.
    assert FORWARDER_TASKS[-1]["ansible.builtin.meta"] == "flush_handlers"
    assert all(
        task.get("ansible.builtin.template", {}).get("src") != "bazelrc.j2"
        for task in BAZEL_TASKS
    )


def test_macos_installs_socat_before_requiring_it() -> None:
    names = [task["name"] for task in FORWARDER_TASKS]
    install = names.index("cache-forwarder | Install socat with Homebrew")
    require = names.index("cache-forwarder | Require socat")
    assert (
        install
        < require
        < names.index("cache-forwarder | Install the macOS forwarder launch daemon")
    )
    task = FORWARDER_TASKS[install]
    assert task["community.general.homebrew"]["name"] == "socat"
    assert "ansible_facts.system == 'Darwin'" in task["when"]


def test_credential_helper_prints_json_header_from_token_file(tmp_path: Path) -> None:
    helper = tmp_path / "credential-helper"
    helper.write_text(HELPER_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    helper.chmod(0o700)
    token_file = tmp_path / "token"
    token_file.write_text("example-read-token\n", encoding="utf-8")
    token_file.chmod(0o600)

    result = subprocess.run(
        [str(helper), "get"],
        input='{"uri":"https://cache.example.com/ac/0123456789abcdef"}\n',
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0
    assert json.loads(result.stdout) == {
        "headers": {"Authorization": ["Bearer example-read-token"]}
    }


@pytest.mark.parametrize("content", [None, "", "\n"])
def test_credential_helper_fails_when_token_is_missing_or_empty(
    tmp_path: Path, content: str | None
) -> None:
    helper = tmp_path / "credential-helper"
    helper.write_text(HELPER_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    helper.chmod(0o700)
    if content is not None:
        token_file = tmp_path / "token"
        token_file.write_text(content, encoding="utf-8")
        token_file.chmod(0o600)

    result = subprocess.run(
        [str(helper), "get"],
        input='{"uri":"https://cache.example.com/ac/0123456789abcdef"}\n',
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode != 0
    assert result.stdout == ""


MEMORY_BLOCK = (
    "# BEGIN host-memory-limits (managed by Ansible): this host only; "
    "later lines win over the quarter-of-host lines above\n"
    "build --local_resources=memory={memory}\n"
    "build --jobs={jobs}\n"
    "# END host-memory-limits\n"
)


@pytest.mark.parametrize(
    "name", ["agent_account_bazel_memory_mb", "agent_account_bazel_jobs"]
)
def test_host_memory_variables_default_to_unset(name: str) -> None:
    assert DEFAULTS[name] == ""
    option = ARGUMENT_SPECS["argument_specs"]["main"]["options"][name]
    assert option["default"] == ""


def test_bazelrc_with_host_memory_limits_renders_block_after_cache_block() -> None:
    rendered = render(
        agent_account_home="/home/agent",
        agent_account_bazel_remote_cache=True,
        agent_account_bazel_memory_mb=24576,
        agent_account_bazel_jobs=6,
    )
    block = MEMORY_BLOCK.format(memory=24576, jobs=6)
    assert rendered.endswith(block)
    assert rendered.index("--remote_retries=0") < rendered.index("BEGIN")


def test_bazelrc_with_host_memory_limits_and_no_cache_block() -> None:
    rendered = render(
        agent_account_home="/home/agent",
        agent_account_bazel_remote_cache=False,
        agent_account_bazel_memory_mb="24576",
        agent_account_bazel_jobs="6",
    )
    assert rendered == BASE_BAZELRC.format(home="/home/agent") + MEMORY_BLOCK.format(
        memory=24576, jobs=6
    )


@pytest.mark.parametrize(
    "variables",
    [
        {},
        {"agent_account_bazel_memory_mb": 24576},
        {"agent_account_bazel_jobs": 6},
    ],
)
def test_bazelrc_without_both_host_memory_values_renders_no_block(
    variables: dict[str, object],
) -> None:
    rendered = render(
        agent_account_home="/home/agent",
        agent_account_bazel_remote_cache=False,
        **variables,
    )
    assert rendered == BASE_BAZELRC.format(home="/home/agent")


def test_gate_command_and_busy_exit_code_are_declared_and_documented() -> None:
    options = ARGUMENT_SPECS["argument_specs"]["main"]["options"]
    readme = (ROLE / "README.md").read_text(encoding="utf-8")
    expected = {
        "agent_account_bazel_gate_command": ("str", "bazelisk run //:preflight"),
        "agent_account_bazel_gate_busy_exit_code": ("int", 75),
    }
    for name, (kind, value) in expected.items():
        assert DEFAULTS[name] == value
        assert (options[name]["type"], options[name]["default"]) == (kind, value)
        assert f"`{name}`" in readme
        assert f"`{value}`" in readme
