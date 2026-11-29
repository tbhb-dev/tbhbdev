"""Check the agent run log source in the host telemetry template."""

from pathlib import Path

import yaml
from jinja2 import Template

# Mutmut runs this test from a deeper copy under packages/tbhbops/mutants.
TEMPLATE_PATH = Path("ansible/roles/host_telemetry/templates/config.alloy.j2")
TEMPLATE = next(
    path / TEMPLATE_PATH
    for path in Path(__file__).parents
    if (path / TEMPLATE_PATH).is_file()
)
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
        **{"host_telemetry_run_log_dir": RUNS_DIR, **variables},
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


def test_the_run_log_directory_comes_from_the_variable() -> None:
    config = render(host_telemetry_run_log_dir="/srv/runs")
    assert '__path__     = "/srv/runs/*.log",' in config
    assert RUNS_DIR not in config


def test_run_log_acls_grant_only_traverse_and_read_access() -> None:
    main = TEMPLATE.parents[1] / "tasks/main.yml"
    tasks = yaml.safe_load(main.read_text(encoding="utf-8"))
    acl = next(
        task for task in tasks if task["name"] == "Grant Alloy access to run logs"
    )
    assert "host_telemetry_run_log_acl" in acl["when"]

    setup = next(task for task in acl["block"] if "block" in task)
    entries = [
        task["ansible.builtin.command"]["argv"][2]
        for task in setup["block"]
        if task.get("ansible.builtin.command", {}).get("argv", [])[:1] == ["setfacl"]
    ]
    assert entries == ["u:alloy:--x", "u:alloy:r-x,d:u:alloy:r--,d:m::---,d:g::---"]
