"""Check the nats role: its unit, LaunchDaemon, config mode, archive pins, expiry check, restart."""

import base64
import json
import os
import plistlib
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import jinja2
import yaml

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "nats"
DEFAULTS = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
SPEC = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())[
    "argument_specs"
]["main"]["options"]
NOW = 1_800_000_000


def _tasks(name: str) -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / name).read_text())


def _render(template: str, **overrides: object) -> str:
    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader(ROLE / "templates"),
        undefined=jinja2.StrictUndefined,
    )
    return environment.get_template(template).render(
        DEFAULTS | {"ansible_managed": "Ansible managed"} | overrides
    )


def _jwt(claims: dict) -> str:
    def part(value: dict) -> str:
        raw = json.dumps(value).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    return f"{part({'alg': 'x'})}.{part(claims)}.sig"


def _credential_check() -> str:
    (task,) = (t for t in _tasks("main.yml") if t["name"] == "Check the credentials")
    return task["ansible.builtin.assert"]["that"][0]


def _fresh(*jwts: str, days: int = 14) -> bool:
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.filters["b64decode"] = base64.b64decode
    environment.filters["from_json"] = json.loads
    environment.globals["now"] = lambda **_: datetime.fromtimestamp(NOW, UTC)
    check = environment.compile_expression(_credential_check())
    return all(check(item=jwt, nats_credential_min_days=days) for jwt in jwts)


def test_the_unit_sets_the_memory_limit_weights_and_stop_signal() -> None:
    unit = _render("nats.service.j2", nats_bin="/opt/nats/2.15.3/nats-server")
    assert "MemoryMax=2G\n" in unit
    assert "CPUWeight=200\n" in unit
    assert "IOWeight=200\n" in unit
    assert "KillSignal=SIGUSR2\n" in unit
    assert "User=nats\n" in unit
    assert "ExecStart=/opt/nats/2.15.3/nats-server -c /etc/nats/nats.conf\n" in unit


def test_the_launch_daemon_runs_the_server_as_the_service_account() -> None:
    plist = plistlib.loads(
        _render("nats.plist.j2", nats_bin="/opt/nats/nats-server").encode()
    )
    assert plist["Label"] == DEFAULTS["nats_launchd_label"]
    assert plist["UserName"] == "nats"
    assert plist["ProgramArguments"] == [
        "/opt/nats/nats-server",
        "-c",
        "/etc/nats/nats.conf",
    ]


def test_the_config_is_closed_to_others() -> None:
    (task,) = (
        t["ansible.builtin.template"]
        for t in _tasks("config.yml")
        if "nats.conf.j2" in str(t.get("ansible.builtin.template", {}).get("src"))
    )
    assert task["mode"] == "0640"
    assert task["group"] == "{{ nats_group }}"
    assert task["owner"] == "root"


def test_every_platform_has_a_pinned_archive_checksum() -> None:
    sums = DEFAULTS["nats_archive_sha256"]
    assert set(sums) == {"linux_amd64", "linux_arm64", "darwin_amd64", "darwin_arm64"}
    assert all(re.fullmatch(r"[0-9a-f]{64}", value) for value in sums.values())
    assert len(set(sums.values())) == 4


def test_a_credential_near_expiry_fails_the_check() -> None:
    far, soon = _jwt({"exp": NOW + 30 * 86400}), _jwt({"exp": NOW + 3 * 86400})
    assert _fresh(far, far, _jwt({"sub": "no expiry"}))
    assert not _fresh(far, soon)
    assert not _fresh(soon, far)
    assert not _fresh(_jwt({"exp": NOW - 1}), far)


def test_the_specs_cover_the_inputs_the_tasks_need() -> None:
    required = {name for name, option in SPEC.items() if option.get("required")}
    assert {"nats_server_name", "nats_route_password", "nats_operator_jwt"} <= required
    assert not required & set(DEFAULTS)


def test_the_playbook_applies_the_role_one_host_at_a_time() -> None:
    (play,) = yaml.safe_load((ANSIBLE / "playbooks" / "nats.yml").read_text())
    assert play["hosts"] == "nats"
    assert play["serial"] == 1
    assert play["roles"] == ["nats"]


def test_the_restart_waits_for_the_old_process_to_exit(tmp_path: Path) -> None:
    # The stop command returns at once, as `nats-server --signal` does.
    stop = tmp_path / "stop"
    stop.write_text("#!/bin/sh\nexit 0\n")
    stop.chmod(0o755)
    started = time.monotonic()
    sleeper = subprocess.Popen(["sleep", "4"])
    # Reap the child at once: a zombie still answers `kill -0`.
    threading.Thread(target=sleeper.wait, daemon=True).start()
    playbook = tmp_path / "play.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "ansible_python_interpreter": sys.executable,
                        "nats_old_pid": str(sleeper.pid),
                        "nats_stop_command": [str(stop)],
                        "nats_stop_wait_delay": 1,
                    },
                    "tasks": [
                        {
                            "ansible.builtin.include_role": {
                                "name": "nats",
                                "tasks_from": "stop",
                            }
                        }
                    ],
                }
            ]
        )
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ansible.cli.playbook",
            "-i",
            "localhost,",
            str(playbook),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "PYTHONPATH": os.pathsep.join(sys.path),
            "HOME": str(tmp_path),
            "ANSIBLE_HOME": str(tmp_path),
            "ANSIBLE_ROLES_PATH": str(ANSIBLE / "roles"),
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert time.monotonic() - started >= 3.9
