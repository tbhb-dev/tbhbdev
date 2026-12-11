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
    "nats_host_class": "storage",
    "nats_storage_image": IMAGE,
    "nats_container_name": "nats",
    "nats_container_id": 65532,
    "nats_container_pids": 256,
    "nats_config_dir": "/etc/nats",
    "nats_single_config_dir": "/opt/nats-b",
    "nats_cpus": 1.5,
    "nats_environment": "lab",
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


def _render(name: str, **overrides: Any) -> str:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(ROLE / "templates"),
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        keep_trailing_newline=True,
    )
    return env.get_template(name).render(VARS | overrides)


def _service(**overrides: Any) -> dict[str, Any]:
    compose = yaml.safe_load(_render("compose.yaml.j2", **overrides))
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


def _boot(
    tmp_path: Path, *, addresses: str, docker_ready_after: int = 0
) -> tuple[int, str]:
    calls = tmp_path / "calls"
    for name, body in {
        "ip": f"printf '%s\\n' '{addresses}'",
        "sleep": "exit 0",
        "docker": (
            f'echo docker "$@" >> "{calls}"\n'
            f'[ "$(wc -l < "{calls}")" -gt {docker_ready_after} ]'
        ),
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
        timeout=10,
    )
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


@pytest.mark.parametrize(
    ("ready_after", "exit_status", "starts"), [(2, 0, 3), (60, 1, 60)]
)
def test_the_boot_script_retries_docker_within_the_boot_window(
    tmp_path: Path, ready_after: int, exit_status: int, starts: int
) -> None:
    status, calls = _boot(
        tmp_path,
        addresses=f"    inet {ADDRESS}/24 scope global wg0",
        docker_ready_after=ready_after,
    )
    assert (status, calls) == (exit_status, "docker start nats\n" * starts)


def test_the_restart_task_restarts_the_container_by_name() -> None:
    tasks = yaml.safe_load((ROLE / "tasks/restart_storage.yml").read_text())
    argv = tasks[0]["ansible.builtin.command"]["argv"]
    assert argv[:2] == ["docker", "restart"]
    assert argv[-1] == "{{ nats_container_name }}"


def _storage_config_vars() -> dict[str, str]:
    (task,) = yaml.safe_load((ROLE / "tasks/render_storage.yml").read_text())
    return {name: f"{name}-value" for name in task["vars"]} | {
        "routes": [],
        "accounts": {},
    }


def test_the_storage_config_is_private_to_the_container_user() -> None:
    (task,) = yaml.safe_load((ROLE / "tasks/render_storage.yml").read_text())
    template = task["ansible.builtin.template"]
    assert template["mode"] == "0600"
    assert template["owner"] == "{{ nats_container_id }}"
    assert task["no_log"] is True
    assert task["diff"] is False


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


SINGLE = {
    "nats_host_class": "single",
    "nats_container_name": "nats-b",
    "nats_client_port": 4223,
    "nats_cluster_port": 6223,
    "nats_monitor_port": 8223,
    "nats_memory_max": "2G",
    "nats_environment": "staging",
}


def test_the_single_container_has_a_named_volume_and_its_own_limits() -> None:
    compose = yaml.safe_load(_render("compose.yaml.j2", **SINGLE))
    service = compose["services"]["nats"]
    assert compose["name"] == "nats-b"
    assert service["container_name"] == "nats-b"
    assert service["mem_limit"] == "2g"
    assert service["cpus"] == 1.5
    assert service["labels"] == {"environment": "staging"}
    assert service["ports"] == [
        f"{ADDRESS}:4223:4223/tcp",
        f"{ADDRESS}:6223:6223/tcp",
        "127.0.0.1:8223:8223/tcp",
    ]
    assert {"type": "volume", "source": "nats-b-data", "target": "/data"} in service[
        "volumes"
    ]
    assert compose["volumes"] == {"nats-b-data": {}}
    assert [v["source"] for v in service["volumes"]] == ["/opt/nats-b", "nats-b-data"]


def test_the_single_class_leaves_the_voter_paths_and_the_systemd_unit_alone() -> None:
    text = (ROLE / "tasks/single.yml").read_text()
    for touched in ("systemd", "/etc/nats", "/var/lib/nats", "nats_config_dir"):
        assert touched not in text
    for touched in ("nats_store_dir", "nats_log_dir", "nats_binary", "nats_user"):
        assert touched not in text
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    names = [task["name"] for task in tasks]
    assert names[:4] == [
        "Run the storage variant",
        "Run the single variant",
        "End the role on the container host classes",
        "Create the service account",
    ]
    assert tasks[2]["when"] == "nats_host_class in ['storage', 'single']"


def test_the_single_config_has_jetstream_on_and_no_routes() -> None:
    tasks = yaml.safe_load((ROLE / "tasks/single.yml").read_text())
    (task,) = (t for t in tasks if t["name"] == "single | Render the server config")
    assert task["vars"]["node_class"] == "single"
    assert task["vars"]["routes"] == []
    assert task["vars"]["store_dir"] == "/data/jetstream"


def test_the_ownership_step_uses_the_volume_name_compose_creates() -> None:
    tasks = yaml.safe_load((ROLE / "tasks/single.yml").read_text())
    (task,) = (
        t
        for t in tasks
        if t["name"] == "single | Give the container user the data volume"
    )
    # Compose prefixes a volume with its project name, which is the container name.
    assert (
        "{{ nats_container_name }}_{{ nats_container_name }}-data:/data"
        in task["ansible.builtin.command"]["argv"]
    )
