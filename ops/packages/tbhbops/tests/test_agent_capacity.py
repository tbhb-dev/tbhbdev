"""Check the agent-capacity playbook and role OTLP endpoint configuration."""

from pathlib import Path

import yaml
from jinja2 import Template

ANSIBLE = next(
    path / "ops" / "ansible"
    for path in Path(__file__).parents
    if (path / "ops" / "ansible").is_dir()
)
ROLE = ANSIBLE / "roles" / "agent_capacity"


def test_agent_capacity_playbook_targets_unix_agent_hosts_serially() -> None:
    playbook = ANSIBLE / "playbooks" / "agent-capacity.yml"
    assert playbook.is_file(), f"Missing playbook: {playbook}"
    plays = yaml.safe_load(playbook.read_text(encoding="utf-8"))
    assert isinstance(plays, list) and len(plays) == 1
    play = plays[0]
    assert play["hosts"] == "agent_hosts:!windows"
    assert play["serial"] == 1
    assert play["gather_facts"] is True
    assert play["become"] is True
    assert play["roles"] == ["agent_capacity"]


def test_agent_capacity_role_defaults_and_specs_otlp_service() -> None:
    defaults = yaml.safe_load(
        (ROLE / "defaults" / "main.yml").read_text(encoding="utf-8")
    )
    assert defaults["agent_capacity_otlp_endpoint"] == ""
    assert defaults["agent_capacity_otlp_service"] == "otlp"

    specs = yaml.safe_load(
        (ROLE / "meta" / "argument_specs.yml").read_text(encoding="utf-8")
    )
    options = specs["argument_specs"]["main"]["options"]
    assert "agent_capacity_otlp_service" in options


def test_agent_capacity_role_derives_otlp_endpoint_from_tailscale() -> None:
    tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text(encoding="utf-8"))
    set_facts = [
        task["ansible.builtin.set_fact"]
        for task in tasks
        if "ansible.builtin.set_fact" in task
    ]
    endpoint_facts = [
        fact for fact in set_facts if "agent_capacity_otlp_endpoint" in fact
    ]
    assert len(endpoint_facts) == 1
    assert "MagicDNSSuffix" in endpoint_facts[0]["agent_capacity_otlp_endpoint"]
    assert (
        "agent_capacity_otlp_service"
        in endpoint_facts[0]["agent_capacity_otlp_endpoint"]
    )


def test_agent_capacity_templates_render_otlp_endpoint() -> None:
    endpoint = "http://otlp.example.invalid:4318"
    context = {
        "ansible_managed": "Ansible managed",
        "agent_capacity_user": "agent",
        "agent_capacity_binary": "/usr/local/bin/agent-capacity",
        "agent_capacity_effective_spool_dir": "/home/agent/.local/state/agent-capacity/spool",
        "agent_capacity_interval": "60s",
        "agent_capacity_otlp_protocol": "http/protobuf",
        "agent_capacity_otlp_endpoint": endpoint,
        "agent_capacity_codex_home": "",
        "agent_capacity_codex_account": "primary",
        "agent_capacity_claude_transcripts": "",
        "agent_capacity_claude_account": "primary",
        "agent_capacity_identity": {"home": "/home/agent", "uid": 1000, "gid": 1000},
    }
    service = Template(
        (ROLE / "templates" / "agent-capacity.service.j2").read_text(encoding="utf-8")
    ).render(**context)
    plist = Template(
        (ROLE / "templates" / "dev.tbhb.agent-capacity.plist.j2").read_text(
            encoding="utf-8"
        )
    ).render(**context)
    assert f"Environment=OTEL_EXPORTER_OTLP_ENDPOINT={endpoint}" in service
    assert f"<string>{endpoint}</string>" in plist


def test_agent_capacity_retires_old_probe_launch_files_after_the_collector_starts() -> (
    None
):
    defaults = yaml.safe_load(
        (ROLE / "defaults" / "main.yml").read_text(encoding="utf-8")
    )
    assert defaults["agent_capacity_retired_units"] == []
    for name, path in (
        ("linux", "/etc/systemd/system/{{ item }}"),
        ("macos", "/Library/LaunchDaemons/{{ item }}.plist"),
    ):
        tasks = yaml.safe_load(
            (ROLE / "tasks" / f"{name}.yml").read_text(encoding="utf-8")
        )
        removals = [
            task
            for task in tasks
            if task.get("ansible.builtin.file", {}).get("state") == "absent"
        ]
        assert [task["ansible.builtin.file"]["path"] for task in removals] == [path]
        assert removals[0]["loop"] == "{{ agent_capacity_retired_units }}"
        assert tasks.index(removals[0]) == len(tasks) - 1
