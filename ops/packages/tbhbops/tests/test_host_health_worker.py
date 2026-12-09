"""Keep the host-health worker role one account, one unit, and no Schedule."""

from pathlib import Path

import yaml
from jinja2 import Template

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "host_health_worker"
PLAYBOOKS = ANSIBLE / "playbooks"
# Obviously fake values: the real ones belong to the deployment repository.
CONTEXT = {
    "ansible_managed": "Ansible managed",
    "host_health_worker_account": "temporal-health",
    "host_health_worker_binary": "/usr/local/bin/host-health",
    "host_health_worker_state_dir": "/var/lib/temporal-health",
    "host_health_worker_host": "host-a",
    "host_health_worker_address": "fake.example:7233",
    "host_health_worker_tls_ca": "/fake/ca.pem",
    "host_health_worker_health_address": "127.0.0.1:8080",
    "host_health_worker_renew_url": "https://ca.example.invalid/renew",
    "host_health_worker_renew_root": "/fake/root.pem",
}


def _render(name: str) -> str:
    return Template((ROLE / "templates" / name).read_text(encoding="utf-8")).render(
        **CONTEXT
    )


def test_linux_unit_is_sandboxed_and_sets_every_setting_as_a_flag() -> None:
    lines = _render("host-health-worker.service.j2").splitlines()
    assert "User=temporal-health" in lines
    assert "ProtectHome=yes" in lines
    assert "MemoryMax=64M" in lines
    assert "ReadWritePaths=/var/lib/temporal-health" in lines
    (exec_start,) = [line for line in lines if line.startswith("ExecStart=")]
    for flag in (
        "-host host-a",
        "-address fake.example:7233",
        "-tls-ca /fake/ca.pem",
        "-tls-cert /var/lib/temporal-health/client.crt",
        "-tls-key /var/lib/temporal-health/client.key",
        "-renew-url https://ca.example.invalid/renew",
        "-renew-root /fake/root.pem",
    ):
        assert flag in exec_start
    assert "Environment=" not in "\n".join(lines)


def test_macos_property_list_keeps_the_worker_alive() -> None:
    plist = _render("dev.tbhb.host-health-worker.plist.j2")
    assert "<key>UserName</key>\n    <string>temporal-health</string>" in plist
    assert "<key>KeepAlive</key>\n    <true/>" in plist
    assert "<string>-tls-key</string>\n        <string>/var/lib" in plist
    assert "<string>-host</string>\n        <string>host-a</string>" in plist


def test_role_creates_a_hidden_locked_account_and_a_private_state_folder() -> None:
    text = (ROLE / "tasks" / "main.yml").read_text(encoding="utf-8")
    tasks = yaml.safe_load(text)
    user = next(t for t in tasks if "ansible.builtin.user" in t)["ansible.builtin.user"]
    assert user["password_lock"] == "{{ ansible_facts.system == 'Linux' }}"
    assert user["hidden"] == "{{ ansible_facts.system == 'Darwin' or omit }}"
    state = next(t for t in tasks if "state folder" in t["name"])
    assert state["ansible.builtin.file"]["mode"] == "0700"


def test_only_the_schedule_playbook_applies_the_schedule() -> None:
    for path in ROLE.rglob("*"):
        if path.is_file() and "molecule" not in path.parts:
            assert "schedule" not in path.read_text(encoding="utf-8").lower(), path
    worker = (PLAYBOOKS / "host-health.yml").read_text(encoding="utf-8")
    assert "schedule" not in worker.lower()
    schedule = (PLAYBOOKS / "host-health-schedule.yml").read_text(encoding="utf-8")
    (play,) = yaml.safe_load(schedule)
    (task,) = play["tasks"]
    argv = task["ansible.builtin.command"]["argv"]
    assert argv[1:3] == ["schedule", "apply"]
    assert not {"systemd", "launchctl", "restart", "role"} & set(schedule.split())
