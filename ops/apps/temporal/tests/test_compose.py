import re
from pathlib import Path
from typing import Any

import pytest
import yaml

COMPOSE = Path(__file__).parents[1] / "compose.yaml"


@pytest.fixture
def compose() -> dict[str, Any]:
    return yaml.safe_load(COMPOSE.read_text())


def test_services_are_hardened(compose: dict[str, Any]) -> None:
    assert set(compose["services"]) == {"postgres", "schema", "temporal"}
    for service in compose["services"].values():
        assert "ports" not in service
        assert service["cap_drop"] == ["ALL"]
        assert "no-new-privileges:true" in service["security_opt"]
        assert service["mem_limit"]
        assert re.fullmatch(r"[^@]+@sha256:[0-9a-f]{64}", service["image"])


def test_services_share_one_network(compose: dict[str, Any]) -> None:
    (network,) = compose["networks"]
    for service in compose["services"].values():
        assert set(service.get("networks", ["default"])) == {network}


def test_host_paths_are_required(compose: dict[str, Any]) -> None:
    volumes = compose["services"]["postgres"]["volumes"]
    binds = {bind["target"]: bind for bind in volumes if isinstance(bind, dict)}
    assert re.fullmatch(
        r"\$\{TEMPORAL_VOLUME:\?[^}]*\}/pgdata",
        binds["/var/lib/postgresql/data/pgdata"]["source"],
    )
    assert binds["/var/lib/postgresql/data/pgdata"]["bind"] == {
        "create_host_path": False
    }
    assert re.fullmatch(
        r"\$\{POSTGRES_LOG_DIR:\?[^}]*\}",
        binds["/var/log/postgresql"]["source"],
    )
    assert binds["/var/log/postgresql"]["bind"] == {"create_host_path": False}


def test_file_mounts_are_read_only(compose: dict[str, Any]) -> None:
    postgres_volumes = compose["services"]["postgres"]["volumes"]
    schema_volumes = compose["services"]["schema"]["volumes"]
    assert "./roles.sql:/etc/postgresql/roles.sql:ro" in postgres_volumes
    assert "./schema-job.sh:/etc/temporal/schema-job.sh:ro" in schema_volumes
    for service in compose["services"].values():
        for volume in service.get("volumes", []):
            if isinstance(volume, str):
                assert volume.endswith(":ro")


def test_server_environment(compose: dict[str, Any]) -> None:
    environment = compose["services"]["temporal"]["environment"]
    assert environment["NUM_HISTORY_SHARDS"] == "128"
    assert environment.get("TEMPORAL_ALLOW_NO_AUTH", "true") == "true"
