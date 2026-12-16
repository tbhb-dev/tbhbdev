"""Check the agent-capacity playbook and role OTLP endpoint configuration."""

import plistlib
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


def test_agent_capacity_role_derives_effective_source_paths() -> None:
    tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text(encoding="utf-8"))
    set_facts = [
        task["ansible.builtin.set_fact"]
        for task in tasks
        if "ansible.builtin.set_fact" in task
    ]
    identity_facts = [fact for fact in set_facts if "agent_capacity_identity" in fact]
    assert len(identity_facts) == 1
    fact = identity_facts[0]

    codex_expr = fact["agent_capacity_effective_codex_home"]
    assert "agent_capacity_codex_home" in codex_expr
    assert "agent_capacity_lookup.stdout | from_json" in codex_expr
    assert "/.codex" in codex_expr

    claude_expr = fact["agent_capacity_effective_claude_transcripts"]
    assert "agent_capacity_claude_transcripts" in claude_expr
    assert "agent_capacity_lookup.stdout | from_json" in claude_expr
    assert "/.claude/projects" in claude_expr


def _render_templates(**overrides: object) -> tuple[str, str]:
    context: dict[str, object] = {
        "ansible_managed": "Ansible managed",
        "agent_capacity_user": "agent",
        "agent_capacity_binary": "/usr/local/bin/agent-capacity",
        "agent_capacity_effective_spool_dir": "/home/agent/.local/state/agent-capacity/spool",
        "agent_capacity_interval": "60s",
        "agent_capacity_otlp_protocol": "http/protobuf",
        "agent_capacity_otlp_endpoint": "http://otlp.example.invalid:4318",
        "agent_capacity_effective_codex_home": "/home/agent/.codex",
        "agent_capacity_codex_account": "primary",
        "agent_capacity_effective_claude_transcripts": "/home/agent/.claude/projects",
        "agent_capacity_claude_account": "primary",
        "agent_capacity_identity": {"home": "/home/agent", "uid": 1000, "gid": 1000},
    }
    context.update(overrides)
    service = Template(
        (ROLE / "templates" / "agent-capacity.service.j2").read_text(encoding="utf-8")
    ).render(**context)
    plist = Template(
        (ROLE / "templates" / "dev.tbhb.agent-capacity.plist.j2").read_text(
            encoding="utf-8"
        )
    ).render(**context)
    return service, plist


def test_agent_capacity_templates_render_otlp_endpoint() -> None:
    endpoint = "http://otlp.example.invalid:4318"
    service, plist = _render_templates(agent_capacity_otlp_endpoint=endpoint)
    assert f"Environment=OTEL_EXPORTER_OTLP_ENDPOINT={endpoint}" in service
    assert f"<string>{endpoint}</string>" in plist
    assert "Environment=CODEX_HOME=/home/agent/.codex" in service
    assert (
        "Environment=AGENT_CAPACITY_CLAUDE_TRANSCRIPTS=/home/agent/.claude/projects"
        in service
    )
    assert "<key>CODEX_HOME</key>\n        <string>/home/agent/.codex</string>" in plist
    assert (
        "<key>AGENT_CAPACITY_CLAUDE_TRANSCRIPTS</key>\n"
        "        <string>/home/agent/.claude/projects</string>"
    ) in plist


def test_agent_capacity_templates_render_explicit_source_overrides() -> None:
    service, plist = _render_templates(
        agent_capacity_codex_account="work",
        agent_capacity_claude_account="personal",
        agent_capacity_effective_codex_home="/var/lib/codex",
        agent_capacity_effective_claude_transcripts="/var/lib/claude/a,/var/lib/claude/b",
    )
    assert "Environment=CODEX_HOME=/var/lib/codex" in service
    assert "--codex-source=work --claude-source=personal" in service
    assert "<string>--codex-source=work</string>" in plist
    assert "<string>--claude-source=personal</string>" in plist
    assert (
        "Environment=AGENT_CAPACITY_CLAUDE_TRANSCRIPTS=/var/lib/claude/a,/var/lib/claude/b"
        in service
    )
    assert "<key>CODEX_HOME</key>\n        <string>/var/lib/codex</string>" in plist
    assert (
        "<key>AGENT_CAPACITY_CLAUDE_TRANSCRIPTS</key>\n"
        "        <string>/var/lib/claude/a,/var/lib/claude/b</string>"
    ) in plist


def test_agent_capacity_macos_session_jobs_restart_after_every_exit() -> None:
    tasks = yaml.safe_load((ROLE / "tasks" / "macos.yml").read_text(encoding="utf-8"))
    task = next(
        task
        for task in tasks
        if "ansible.builtin.include_tasks" in task
        and task.get("loop") == "{{ agent_capacity_sessions }}"
    )
    assert task["ansible.builtin.include_tasks"].endswith("/tasks/launch-daemon.yml")
    assert task["vars"]["launch_daemon_label"] == "{{ agent_capacity_session.label }}"
    assert task["vars"]["launch_daemon_source"].endswith(
        "/templates/dev.tbhb.agent-capacity.plist.j2"
    )
    assert task["loop_control"]["loop_var"] == "agent_capacity_session"
    for label, arguments in (
        (
            "dev.tbhb.agent-capacity.claude-work",
            [
                "session",
                "run",
                "--instance=claude-work",
                "--alias-root=/var/lib/a&b",
                "--alias-file=/var/lib/a&b/approved",
                "--exporter=/usr/local/bin/agent-capacity",
            ],
        ),
        (
            "dev.tbhb.agent-capacity.agy-work",
            ["probe", "--vendor=agy", "--account=work", "--interval=5m"],
        ),
    ):
        _, rendered = _render_templates(
            agent_capacity_session={"label": label, "arguments": arguments}
        )
        job = plistlib.loads(rendered.encode())
        assert job["Label"] == label
        assert job["ProgramArguments"] == [
            "/usr/local/bin/agent-capacity",
            *arguments,
            "--spool-dir=/home/agent/.local/state/agent-capacity/spool",
        ]
        assert job["RunAtLoad"] is True
        assert job["KeepAlive"] is True
        assert job["ThrottleInterval"] == 30


def test_agent_capacity_macos_proves_the_daemon_loaded_its_settings() -> None:
    tasks = yaml.safe_load((ROLE / "tasks" / "macos.yml").read_text(encoding="utf-8"))
    restart = next(i for i, t in enumerate(tasks) if "kickstart" in str(t))
    proof = [t for t in tasks[restart + 1 :] if "'print'" in str(t)]
    assert len(proof) == 1
    task = proof[0]
    assert task["ansible.builtin.command"]["argv"][1:] == [
        "print",
        "system/dev.tbhb.agent-capacity",
    ]
    assert task["changed_when"] is False
    assert task["until"].count("agent_capacity_otlp_endpoint") == 1
    assert "state = running" in task["until"]
    assert "agent_capacity_run" in str(task["when"])
    assert "not ansible_check_mode" in task["when"]


def test_agent_capacity_macos_retires_old_probe_files_after_the_proof() -> None:
    tasks = yaml.safe_load((ROLE / "tasks" / "macos.yml").read_text(encoding="utf-8"))
    names = [t["name"] for t in tasks]
    proof = names.index("macos | Prove the running daemon loaded the rendered settings")
    unload = tasks[names.index("macos | Unload the old probe launch files")]
    remove = tasks[names.index("macos | Remove the old probe launch files")]
    assert names.index(unload["name"]) > proof < names.index(remove["name"])
    assert names.index(unload["name"]) < names.index(remove["name"])
    assert unload["ansible.builtin.command"]["argv"][:2] == [
        "/bin/launchctl",
        "bootout",
    ]
    assert unload["failed_when"] is False
    assert remove["ansible.builtin.file"]["state"] == "absent"
    for task in (unload, remove):
        assert task["loop"] == "{{ agent_capacity_retired_launch_files }}"
        assert "agent_capacity_run" in str(task["when"])


def test_agent_capacity_macos_points_host_clones_at_the_monorepo() -> None:
    tasks = yaml.safe_load((ROLE / "tasks" / "macos.yml").read_text(encoding="utf-8"))
    task = next(
        t for t in tasks if t["name"].endswith("Point the host clones at the monorepo")
    )
    argv = task["ansible.builtin.command"]["argv"]
    assert argv[:2] == ["git", "-C"]
    assert argv[3:6] == ["remote", "set-url", "origin"]
    assert "agent_capacity_monorepo_remote" in argv[6]
    assert task["loop"] == "{{ agent_capacity_host_clones }}"
    assert task["become_user"] == "{{ agent_capacity_user }}"
    assert "agent_capacity_monorepo_remote | length > 0" in task["when"]


def test_agent_capacity_cutover_variables_default_to_nothing() -> None:
    defaults = yaml.safe_load(
        (ROLE / "defaults" / "main.yml").read_text(encoding="utf-8")
    )
    assert defaults["agent_capacity_retired_launch_files"] == []
    assert defaults["agent_capacity_host_clones"] == []
    assert defaults["agent_capacity_monorepo_remote"] == ""
    specs = yaml.safe_load(
        (ROLE / "meta" / "argument_specs.yml").read_text(encoding="utf-8")
    )
    options = specs["argument_specs"]["main"]["options"]
    for name in (
        "agent_capacity_retired_launch_files",
        "agent_capacity_host_clones",
        "agent_capacity_monorepo_remote",
    ):
        assert name in options
