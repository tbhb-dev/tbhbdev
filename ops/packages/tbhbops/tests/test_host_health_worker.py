"""Check the host-health worker role, its playbooks, and its launch files."""

import plistlib
from pathlib import Path

import yaml
from jinja2 import Template

ANSIBLE = next(
    path / "ops" / "ansible"
    for path in Path(__file__).parents
    if (path / "ops" / "ansible").is_dir()
)
ROLE = ANSIBLE / "roles" / "host_health_worker"
CONTEXT: dict[str, object] = {
    "ansible_managed": "Ansible managed",
    "host_health_worker_user": "temporal-health",
    "host_health_worker_binary": "/usr/local/bin/host-health",
    "host_health_worker_host": "host-a",
    "host_health_worker_address": "temporal.example.invalid:7233",
    "host_health_worker_health_address": "127.0.0.1:8080",
    "host_health_worker_renew_url": "https://ca.example.invalid/renew",
    "host_health_worker_effective_state_dir": "/var/lib/host-health",
    "host_health_worker_effective_tls_ca": "/var/lib/host-health/ca.crt",
    "host_health_worker_effective_renew_root": "/var/lib/host-health/root.crt",
}
FLAGS = [
    "-host host-a",
    "-address temporal.example.invalid:7233",
    "-tls-ca /var/lib/host-health/ca.crt",
    "-tls-cert /var/lib/host-health/client.crt",
    "-tls-key /var/lib/host-health/client.key",
    "-renew-url https://ca.example.invalid/renew",
    "-renew-root /var/lib/host-health/root.crt",
    "-health-address 127.0.0.1:8080",
]


def _render(name: str) -> str:
    return Template((ROLE / "templates" / name).read_text(encoding="utf-8")).render(
        **CONTEXT
    )


def test_linux_unit_sets_every_flag_and_the_sandbox() -> None:
    lines = _render("host-health-worker.service.j2").splitlines()
    exec_start = next(line for line in lines if line.startswith("ExecStart="))
    assert exec_start.startswith("ExecStart=/usr/local/bin/host-health ")
    for flag in FLAGS:
        assert f" {flag}" in exec_start
    for setting in (
        "User=temporal-health",
        "ProtectHome=yes",
        "MemoryMax=64M",
        "NoNewPrivileges=true",
        "ReadWritePaths=/var/lib/host-health",
    ):
        assert setting in lines


def test_macos_property_list_keeps_the_worker_alive_with_every_flag() -> None:
    plist = plistlib.loads(_render("dev.tbhb.host-health-worker.plist.j2").encode())
    assert plist["Label"] == "dev.tbhb.host-health-worker"
    assert plist["UserName"] == "temporal-health"
    assert plist["KeepAlive"] is True
    assert plist["RunAtLoad"] is True
    assert " ".join(plist["ProgramArguments"]) == (
        "/usr/local/bin/host-health " + " ".join(FLAGS)
    )


def test_role_creates_the_account_and_locks_the_state_folder() -> None:
    for name in ("linux.yml", "macos.yml"):
        tasks = yaml.safe_load((ROLE / "tasks" / name).read_text(encoding="utf-8"))
        users = [
            t["ansible.builtin.user"] for t in tasks if "ansible.builtin.user" in t
        ]
        assert len(users) == 1
        assert users[0]["uid"] == "{{ host_health_worker_uid }}"
    main = (ROLE / "tasks" / "main.yml").read_text(encoding="utf-8")
    assert "mode: '0700'" in main
    assert "mode: '0600'" in main
    linux = (ROLE / "tasks" / "linux.yml").read_text(encoding="utf-8")
    assert "password_lock: true" in linux
    macos = (ROLE / "tasks" / "macos.yml").read_text(encoding="utf-8")
    assert "hidden: true" in macos


def test_only_the_schedule_playbook_applies_the_schedule() -> None:
    role_text = "\n".join(
        path.read_text(encoding="utf-8").lower()
        for path in ROLE.rglob("*")
        if path.is_file() and "molecule" not in path.parts
    )
    assert "schedule" not in role_text

    worker = ANSIBLE / "playbooks" / "host-health.yml"
    assert "schedule" not in worker.read_text(encoding="utf-8").lower()

    text = (ANSIBLE / "playbooks" / "host-health-schedule.yml").read_text(
        encoding="utf-8"
    )
    plays = yaml.safe_load(text)
    assert len(plays) == 1
    assert "roles" not in plays[0]
    assert "schedule" in text
    assert "apply" in text
    for restart in ("restarted", "launchctl", "notify", "kickstart"):
        assert restart not in text
