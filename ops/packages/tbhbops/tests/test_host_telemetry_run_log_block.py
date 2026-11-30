"""Check the agent run log source in the host telemetry template."""

from pathlib import Path

import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template
from jinja2 import Template

# Mutmut runs this test from a deeper copy under packages/tbhbops/mutants.
TEMPLATE_PATH = Path("ansible/roles/host_telemetry/templates/config.alloy.j2")
TEMPLATE = next(
    path / TEMPLATE_PATH
    for path in Path(__file__).parents
    if (path / TEMPLATE_PATH).is_file()
)
TELEMETRY_TASKS = TEMPLATE.parents[1] / "tasks"
ACL_TASKS = "run-log-acl.yml"
RUNS_DIR = "/home/agent/.local/state/tbhbdev/agent-runs"


def render(**variables: object) -> str:
    template = Template(
        TEMPLATE.read_text(encoding="utf-8"),
        trim_blocks=True,
        keep_trailing_newline=True,
    )
    return template.render(
        ansible_managed="Ansible managed",
        host_telemetry_otlp_endpoint="http://otlp.example.example.invalid:4318",
        host_telemetry_recorder_log=False,
        **variables,
    )


def test_every_run_log_in_the_directory_is_read() -> None:
    config = render()
    run_logs = config.split('loki.source.file "run_logs" {', 1)[1].split("\n}", 1)[0]
    assert f'__path__     = "{RUNS_DIR}/*.log",' in config
    assert 'service_name = "tbhbdev-run-log",' in config
    assert (
        'file_match {\n    enabled     = true\n    sync_period = "10s"\n  }' in run_logs
    )


def test_audit_uses_a_literal_path() -> None:
    audit = render().split('loki.source.file "audit" {', 1)[1].split("\n}", 1)[0]
    assert "file_match" not in audit


def test_the_run_name_is_structured_metadata_and_not_a_label() -> None:
    config = render()
    assert 'expression = ".*/(?P<run>[^/]+)\\\\.log$"' in config
    assert "stage.structured_metadata {" in config
    assert 'values = {run = ""}' in config
    assert "stage.labels" not in config
    assert "run          =" not in config


def test_the_run_log_directory_is_not_a_role_variable() -> None:
    role = TEMPLATE.parents[1]
    for name in ("defaults/main.yml", "meta/argument_specs.yml"):
        text = (role / name).read_text(encoding="utf-8")
        assert "host_telemetry_run_log_dir" not in text
        assert "host_telemetry_run_log_acl_home" not in text
    for path in [TEMPLATE, *TELEMETRY_TASKS.glob("*.yml")]:
        text = path.read_text(encoding="utf-8")
        assert "host_telemetry_run_log_dir" not in text
        assert "host_telemetry_run_log_acl_home" not in text


def test_run_log_acls_grant_only_traverse_and_read_access() -> None:
    main = yaml.safe_load((TELEMETRY_TASKS / "main.yml").read_text(encoding="utf-8"))
    assert any(task.get("ansible.builtin.include_tasks") == ACL_TASKS for task in main)
    acl = yaml.safe_load((TELEMETRY_TASKS / ACL_TASKS).read_text(encoding="utf-8"))[0]
    assert "host_telemetry_run_log_acl" in acl["when"]

    setup = next(task for task in acl["block"] if "block" in task)
    entries = [
        task["ansible.builtin.command"]["argv"][2]
        for task in setup["block"]
        if task.get("ansible.builtin.command", {}).get("argv", [])[:1] == ["setfacl"]
    ]
    assert entries == ["u:alloy:--x", "u:alloy:r-x,d:u:alloy:r--,d:m::---,d:g::---"]


def test_account_setup_restores_the_run_log_acl_after_the_mode_resets() -> None:
    main = TEMPLATE.parents[2] / "agent_account/tasks/main.yml"
    tasks = yaml.safe_load(main.read_text(encoding="utf-8"))
    home = next(
        i
        for i, task in enumerate(tasks)
        if task["name"] == "Set the agent home's ownership and mode"
    )
    sweep = next(
        i
        for i, task in enumerate(tasks)
        if task.get("ansible.builtin.include_tasks") == "sweep-schedule.yml"
    )
    restore = next(
        i
        for i, task in enumerate(tasks)
        if task.get("ansible.builtin.include_role")
        == {"name": "host_telemetry", "tasks_from": ACL_TASKS}
    )
    assert home < sweep < restore


def test_existing_run_logs_get_an_effective_read_acl() -> None:
    acl = yaml.safe_load((TELEMETRY_TASKS / ACL_TASKS).read_text(encoding="utf-8"))[0]
    setup = next(task for task in acl["block"] if "block" in task)
    existing = next(
        task
        for task in setup["block"]
        if task["name"] == "run-log-acl | Grant Alloy read access to existing run logs"
    )
    assert existing["become_user"] == "agent"
    assert setup["block"].index(existing) > next(
        i
        for i, task in enumerate(setup["block"])
        if task["name"]
        == "run-log-acl | Grant discovery and inheritable log read access"
    )
    find, read, grant = existing["block"]
    assert find["ansible.builtin.find"] == {
        "paths": RUNS_DIR,
        "patterns": "*.log",
        "file_type": "file",
        "hidden": True,
        "recurse": False,
        "follow": False,
    }
    assert read["loop"] == f"{{{{ {find['register']}.files }}}}"
    assert grant["loop"] == f"{{{{ {read['register']}.results }}}}"
    assert grant["ansible.builtin.command"]["argv"] == [
        "setfacl",
        "-m",
        "u:alloy:r--",
        "-P",
        "--",
        "{{ item.item.path }}",
    ]
    needs_acl = grant["vars"]["acl_needs_update"]
    for entry, expected in [
        ("user:alloy:r--", False),
        ("user:alloy:r--\t#effective:---", True),
        ("group::---", True),
    ]:
        templar = Templar(
            loader=DataLoader(),
            variables={
                "item": {"stdout_lines": [entry]},
                "acl_needs_update": trust_as_template(needs_acl),
            },
        )
        assert (
            templar.evaluate_conditional(trust_as_template(grant["when"])) is expected
        )
