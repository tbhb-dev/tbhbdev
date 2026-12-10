# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Offline tests for the shared Postgres Compose project."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

APP = Path(__file__).parents[1]
COMPOSE = APP / "compose.yaml"

IMAGE_DIGEST_RE = re.compile(r"[^@]+@sha256:[0-9a-f]{64}")
LOCALLY_BUILT_SERVICES = {"postgres"}
LOCAL_IMAGE_RE = re.compile(r"^shared-postgres:[A-Za-z0-9_.-]+$")


@pytest.fixture
def compose() -> dict[str, Any]:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def test_services_are_hardened(compose: dict[str, Any]) -> None:
    expected_services = {
        "postgres",
        "pgbouncer",
        "postgres-exporter",
        "pgbouncer-exporter",
        "alloy",
        "ts",
    }
    assert set(compose["services"]) == expected_services
    for name, service in compose["services"].items():
        assert "ports" not in service
        assert service["mem_limit"]
        # The data host defaults to runsc, whose sandbox cannot use Docker's
        # embedded resolver, so every service must pick runc explicitly.
        assert service["runtime"] == "runc", name
        if name != "ts":
            assert service["cap_drop"] == ["ALL"]
            assert "no-new-privileges:true" in service["security_opt"]
        if name not in LOCALLY_BUILT_SERVICES:
            assert IMAGE_DIGEST_RE.fullmatch(service["image"])


def test_images_are_pinned_by_real_digest(compose: dict[str, Any]) -> None:
    for name, service in compose["services"].items():
        if name in LOCALLY_BUILT_SERVICES:
            continue
        match = re.fullmatch(
            r"[^:@]+(?::\d+)?[^:@]*:[A-Za-z0-9_.-]+@sha256:([0-9a-f]{64})",
            service["image"],
        )
        assert match, f"{name} image must be name:tag@sha256:<64 hex>"
        assert set(match.group(1)) != {"0"}, f"{name} uses a placeholder digest"


def test_no_image_pins_an_all_zero_digest(compose: dict[str, Any]) -> None:
    for name, service in compose["services"].items():
        if name in LOCALLY_BUILT_SERVICES:
            continue
        digest = service["image"].rsplit("@sha256:", 1)[1]
        assert set(digest) != {"0"}, name


def test_postgres_uses_the_locally_built_image_tag(compose: dict[str, Any]) -> None:
    postgres = compose["services"]["postgres"]
    assert postgres["image"] == "shared-postgres:17"
    assert LOCAL_IMAGE_RE.fullmatch(postgres["image"])
    assert "@" not in postgres["image"]
    assert postgres["pull_policy"] == "never"
    assert postgres["user"] == "999:999"


def test_networks_include_backup_and_temporal(compose: dict[str, Any]) -> None:
    networks = compose["networks"]
    assert "default" in networks
    assert "backup" in networks
    assert "temporal" in networks
    assert networks["backup"].get("external") is True
    assert networks["temporal"].get("external") is True

    postgres_networks = set(compose["services"]["postgres"]["networks"])
    assert {"default", "backup", "temporal"} <= postgres_networks


def test_pgbouncer_depends_on_healthy_postgres(compose: dict[str, Any]) -> None:
    pgbouncer = compose["services"]["pgbouncer"]
    assert pgbouncer["depends_on"] == {"postgres": {"condition": "service_healthy"}}


def test_pgbouncer_uses_auth_query(compose: dict[str, Any]) -> None:
    pgbouncer = compose["services"]["pgbouncer"]
    env = pgbouncer["environment"]
    assert pgbouncer["user"] == "70:70"
    assert env["AUTH_TYPE"] == "scram-sha-256"
    assert env["AUTH_USER"] == "pgbouncer_auth"
    # The image's `[databases]` wildcard takes auth_user from DB_USER.
    assert env["DB_USER"] == env["AUTH_USER"]
    assert env["AUTH_DBNAME"] == "postgres"
    assert env["AUTH_FILE"] == "/etc/pgbouncer/userlist.txt"
    assert (
        env["AUTH_QUERY"] == "SELECT usename, passwd FROM pgbouncer_auth.get_auth($1)"
    )
    assert (
        "./.secrets/pgbouncer_userlist:/etc/pgbouncer/userlist.txt:ro"
        in pgbouncer["volumes"]
    )


def test_readme_documents_provision_order_and_pgbouncer_recreate() -> None:
    readme = (APP / "README.md").read_text(encoding="utf-8")
    assert "provision.sh" in readme
    assert "force-recreate pgbouncer" in readme


def test_exporters_depend_on_their_targets(compose: dict[str, Any]) -> None:
    pg_exporter = compose["services"]["postgres-exporter"]
    pgb_exporter = compose["services"]["pgbouncer-exporter"]
    assert "postgres" in pg_exporter["depends_on"]
    assert "pgbouncer" in pgb_exporter["depends_on"]


def test_alloy_mounts_config(compose: dict[str, Any]) -> None:
    alloy = compose["services"]["alloy"]
    assert "./config.alloy:/etc/alloy/config.alloy:ro" in alloy["volumes"]
    assert (APP / "config.alloy").is_file()


def test_alloy_has_a_writable_volume_at_its_storage_path(
    compose: dict[str, Any],
) -> None:
    alloy = compose["services"]["alloy"]
    storage = next(
        arg.split("=", 1)[1]
        for arg in alloy["command"]
        if arg.startswith("--storage.path=")
    )
    mounts = {
        volume["target"]: volume
        for volume in alloy["volumes"]
        if isinstance(volume, dict)
    }
    assert storage in mounts
    assert mounts[storage]["type"] == "volume"
    assert not mounts[storage].get("read_only")
    assert mounts[storage]["source"] in compose["volumes"]
    assert alloy["cap_drop"] == ["ALL"]


def test_alloy_runs_as_the_image_owner_of_its_storage(
    compose: dict[str, Any],
) -> None:
    # The image owns its storage directories as 473:473 with mode 0770, and
    # root cannot override that mode once every capability is dropped.
    alloy = compose["services"]["alloy"]
    assert alloy["user"] == "473:473"
    assert alloy["cap_drop"] == ["ALL"]


def test_ts_sidecar_forwards_pgbouncer(compose: dict[str, Any]) -> None:
    sidecar = compose["services"]["ts"]
    assert sidecar["environment"]["TS_SERVE_CONFIG"] == "/config/serve.json"
    assert "./serve.json:/config/serve.json:ro" in sidecar["volumes"]
    services = json.loads((APP / "serve.json").read_text(encoding="utf-8"))["Services"]
    forwards = {
        port: rule["TCPForward"]
        for service in services.values()
        for port, rule in service["TCP"].items()
    }
    assert "pgbouncer:6432" in forwards.values()


def test_host_paths_are_required_and_file_mounts_are_read_only(
    compose: dict[str, Any],
) -> None:
    volumes = compose["services"]["postgres"]["volumes"]
    binds = {bind["target"]: bind for bind in volumes if isinstance(bind, dict)}
    assert re.fullmatch(
        r"\$\{POSTGRES_DATA_SOURCE:-\$\{POSTGRES_DATA_DIR:\?[^}]*\}/pgdata\}",
        binds["/var/lib/postgresql/data/pgdata"]["source"],
    )
    assert binds["/var/lib/postgresql/data/pgdata"]["bind"] == {
        "create_host_path": False
    }
    assert re.fullmatch(
        r"\$\{POSTGRES_LOG_SOURCE:-\$\{POSTGRES_LOG_DIR:\?[^}]*\}\}",
        binds["/var/log/postgresql"]["source"],
    )
    assert binds["/var/log/postgresql"]["bind"] == {"create_host_path": False}

    for service in compose["services"].values():
        for volume in service.get("volumes", []):
            if isinstance(volume, str):
                assert volume.endswith(":ro")


def test_the_storage_type_defaults_to_bind_and_volumes_are_named(
    compose: dict[str, Any],
) -> None:
    mounts = [
        v
        for name in ("postgres", "alloy")
        for v in compose["services"][name]["volumes"]
        if isinstance(v, dict) and v["target"] == "/var/log/postgresql"
    ] + [
        v
        for v in compose["services"]["postgres"]["volumes"]
        if isinstance(v, dict) and v["target"].endswith("/pgdata")
    ]
    assert len(mounts) == 3
    assert {m["type"] for m in mounts} == {"${POSTGRES_STORAGE_TYPE:-bind}"}
    assert {"postgres-data", "postgres-logs"} <= set(compose["volumes"])


def test_proof_reads_the_exporter_by_a_name_postgres_resolves(
    compose: dict[str, Any],
) -> None:
    playbook = APP.parents[1] / "ansible" / "playbooks" / "postgres-proof.yml"
    match = re.search(r"/dev/tcp/([^/\s]+)/9187", playbook.read_text(encoding="utf-8"))
    assert match, "the proof must read the exporter over /dev/tcp"
    exporter_networks = compose["services"]["postgres-exporter"]["networks"]
    assert set(exporter_networks) <= set(compose["services"]["postgres"]["networks"])
    assert match.group(1) in exporter_networks["default"]["aliases"]
