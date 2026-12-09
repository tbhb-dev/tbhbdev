import copy
import os
import stat
import subprocess
from pathlib import Path
from typing import Any, cast

import jinja2
import pytest
import yaml

ROLE = next(Path(os.environ["TEST_SRCDIR"]).glob("*/ops/ansible/roles/nats"))
ADDRESS = "10.0.0.5"
IMAGE = "nats:2.15.3-alpine@sha256:" + "a" * 64
VARS = {
    "ansible_managed": "managed",
    "nats_storage_image": IMAGE,
    "nats_container_name": "nats",
    "nats_container_id": 65532,
    "nats_container_pids": 256,
    "nats_config_dir": "/etc/nats",
    "nats_bind_addr": ADDRESS,
    "nats_client_port": 4222,
    "nats_cluster_port": 6222,
    "nats_monitor_port": 8222,
    "nats_memory_max": "4G",
    "nats_lame_duck_seconds": 120,
    "nats_lame_duck_grace_seconds": 10,
    "nats_boot_wait_seconds": 300,
    "nats_container_log_size": "100m",
    "nats_container_log_files": 7,
}
# A host-wide setting on a storage host: the key and a value that sets it.
FORBIDDEN: dict[str, Any] = {
    "privileged": True,
    "pid": "host",
    "ipc": "host",
    "uts": "host",
    "userns_mode": "host",
    "network_mode": "host",
    "cap_add": ["SYS_ADMIN"],
    "devices": ["/dev/fuse"],
    "env_file": ["nats.env"],
    "extends": {"file": "base.yaml", "service": "nats"},
    "volumes": [{"type": "bind", "source": "/var/run/docker.sock", "target": "/s"}],
    "security_opt": ["seccomp:unconfined"],
    "ports": [f"{ADDRESS}:4222:4222/tcp", "8222:8222/tcp"],
}
# Keys the container may set, so _violations checks their values.
CHECKED_APART = {"volumes", "ports", "security_opt"}


def _render(name: str) -> str:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(ROLE / "templates"),
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        keep_trailing_newline=True,
    )
    return env.get_template(name).render(VARS)


def _service() -> dict[str, Any]:
    compose = yaml.safe_load(_render("compose.yaml.j2"))
    assert set(compose) == {"name", "services"}
    return cast("dict[str, Any]", compose["services"]["nats"])


def _violations(service: dict[str, Any]) -> list[str]:
    found = [key for key in FORBIDDEN if key not in CHECKED_APART and key in service]
    if service.get("security_opt") != ["no-new-privileges:true"]:
        found.append("security_opt")
    if service.get("cap_drop") != ["ALL"] or service.get("read_only") is not True:
        found.append("cap_drop")
    for volume in service.get("volumes", []):
        source = str(volume.get("source", ""))
        if (
            volume.get("type") != "bind"
            or source in {"/", ""}
            or source.endswith(".sock")
        ):
            found.append("volumes")
        if volume.get("type") == "bind" and not volume.get("read_only"):
            found.append("volumes")
    for port in service["ports"]:
        host, _, rest = port.partition(":")
        if "." not in host or host in {"0.0.0.0", "::"}:
            found.append("ports")
        if rest.startswith("8222:") and host != "127.0.0.1":
            found.append("ports")
    return found


def test_the_rendered_container_sets_nothing_forbidden() -> None:
    service = _service()
    assert _violations(service) == []
    assert service["image"] == IMAGE
    assert service["container_name"] == "nats"
    assert service["stop_signal"] == "SIGUSR2"
    assert service["stop_grace_period"] == "160s"
    assert "127.0.0.1:8222:8222/tcp" in service["ports"]


@pytest.mark.parametrize("key", FORBIDDEN)
def test_each_forbidden_setting_is_found(key: str) -> None:
    service = copy.deepcopy(_service())
    service[key] = FORBIDDEN[key]
    assert _violations(service) != []


def test_a_writable_or_root_mount_is_found() -> None:
    for volume in (
        {"type": "bind", "source": "/etc/nats", "target": "/etc/nats"},
        {"type": "bind", "source": "/", "target": "/host", "read_only": True},
    ):
        service = copy.deepcopy(_service())
        service["volumes"] = [volume]
        assert _violations(service) == ["volumes"]


def _boot(tmp_path: Path, *, addresses: str, docker_status: int = 0) -> tuple[int, str]:
    for name, body in {
        "ip": f"printf '%s\\n' '{addresses}'",
        "sleep": "exit 0",
        "docker": f'echo docker "$@" >> {tmp_path}/calls\nexit {docker_status}',
    }.items():
        tool = tmp_path / name
        tool.write_text(f"#!/bin/sh\n{body}\n")
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    script = tmp_path / "boot.sh"
    script.write_text(_render("start-on-boot.sh.j2"))
    run = subprocess.run(
        ["/bin/sh", script],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    calls = tmp_path / "calls"
    return run.returncode, calls.read_text() if calls.exists() else ""


def test_the_boot_script_starts_the_container_once_the_address_is_up(
    tmp_path: Path,
) -> None:
    status, calls = _boot(tmp_path, addresses=f"    inet {ADDRESS}/24 scope global wg0")
    assert (status, calls) == (0, "docker start nats\n")


def test_the_boot_script_gives_up_when_the_address_never_appears(
    tmp_path: Path,
) -> None:
    status, calls = _boot(tmp_path, addresses="    inet 192.0.2.1/24 scope global eth0")
    assert (status, calls) == (1, "")


def test_the_restart_task_restarts_the_container_by_name() -> None:
    tasks = yaml.safe_load((ROLE / "tasks/restart_storage.yml").read_text())
    argv = tasks[0]["ansible.builtin.command"]["argv"]
    assert argv[:2] == ["docker", "restart"]
    assert argv[-1] == "{{ nats_container_name }}"


def _storage_config_vars() -> dict[str, str]:
    tasks = yaml.safe_load((ROLE / "tasks/storage.yml").read_text())
    (task,) = (t for t in tasks if t["name"] == "storage | Render the server config")
    return {name: f"{name}-value" for name in task["vars"]} | {
        "routes": [],
        "accounts": {},
    }


def test_the_storage_config_is_private_to_the_container_user() -> None:
    tasks = yaml.safe_load((ROLE / "tasks/storage.yml").read_text())
    (task,) = (t for t in tasks if t["name"] == "storage | Render the server config")
    template = task["ansible.builtin.template"]
    assert template["mode"] == "0600"
    assert template["owner"] == "{{ nats_container_id }}"


def test_the_storage_config_leaves_logging_to_the_default_stderr_logger() -> None:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(ROLE.parents[2] / "apps/nats"),
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        keep_trailing_newline=True,
    )
    text = env.get_template("nats.conf.j2").render(_storage_config_vars())
    assert "server_name:" in text
    for directive in ("log_file", "log_size_limit", "log_max_num"):
        assert directive not in text


def test_docker_bounds_its_own_log_growth() -> None:
    logging = _service()["logging"]
    assert logging["driver"] == "json-file"
    assert logging["options"] == {"max-size": "100m", "max-file": "7"}
