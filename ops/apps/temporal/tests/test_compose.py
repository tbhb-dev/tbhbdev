import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

APP = Path(__file__).parents[1]
COMPOSE = APP / "compose.yaml"


@pytest.fixture
def compose() -> dict[str, Any]:
    return yaml.safe_load(COMPOSE.read_text())


def test_services_are_hardened(compose: dict[str, Any]) -> None:
    assert set(compose["services"]) == {
        "schema",
        "temporal",
        "namespaces",
        "ui",
        "ui-tls",
        "alloy",
        "ts",
    }
    for name, service in compose["services"].items():
        assert "ports" not in service
        assert service["mem_limit"]
        if name != "ts":
            assert service["cap_drop"] == ["ALL"]
            assert "no-new-privileges:true" in service["security_opt"]
        assert re.fullmatch(r"[^@]+@sha256:[0-9a-f]{64}", service["image"])


def test_services_share_one_network(compose: dict[str, Any]) -> None:
    (network,) = compose["networks"]
    for service in compose["services"].values():
        assert set(service.get("networks", ["default"])) == {network}


def test_the_project_runs_no_postgres_and_mounts_no_data_volume(
    compose: dict[str, Any],
) -> None:
    assert "postgres" not in compose["services"]
    for service in compose["services"].values():
        assert "postgres" not in service.get("depends_on", {})
        for volume in service.get("volumes", []):
            assert "pgdata" not in str(volume)
            assert "/var/log/postgresql" not in str(volume)


def test_file_mounts_are_read_only(compose: dict[str, Any]) -> None:
    schema_volumes = compose["services"]["schema"]["volumes"]
    assert "./schema-job.sh:/etc/temporal/schema-job.sh:ro" in schema_volumes
    for service in compose["services"].values():
        for volume in service.get("volumes", []):
            if isinstance(volume, str):
                assert volume.endswith(":ro")


def test_namespace_job_runs_once_after_the_server_is_healthy(
    compose: dict[str, Any],
) -> None:
    job = compose["services"]["namespaces"]
    assert job["image"].startswith("temporalio/admin-tools:1.32.2@sha256:")
    assert job["image"] == compose["services"]["schema"]["image"]
    assert job["restart"] == "no"
    assert job["depends_on"] == {"temporal": {"condition": "service_healthy"}}
    assert "./namespaces-job.sh:/etc/temporal/namespaces-job.sh:ro" in job["volumes"]
    assert "./certs/namespaces-client:/certs:ro" in job["volumes"]
    assert job["command"] == ["sh", "/etc/temporal/namespaces-job.sh"]


def test_server_environment(compose: dict[str, Any]) -> None:
    environment = compose["services"]["temporal"]["environment"]
    assert environment["NUM_HISTORY_SHARDS"] == "128"
    assert environment.get("TEMPORAL_ALLOW_NO_AUTH", "true") == "true"


def test_server_requires_client_certificates(compose: dict[str, Any]) -> None:
    environment = compose["services"]["temporal"]["environment"]
    assert environment["TEMPORAL_TLS_REQUIRE_CLIENT_AUTH"] == "true"
    for variable in (
        "TEMPORAL_TLS_SERVER_CA_CERT",
        "TEMPORAL_TLS_CLIENT1_CA_CERT",
        "TEMPORAL_TLS_CLIENT2_CA_CERT",
    ):
        assert environment[variable] == "/certs/ca.pem"
    assert environment["TEMPORAL_TLS_INTERNODE_SERVER_NAME"] == "temporal"
    assert environment["TEMPORAL_TLS_FRONTEND_SERVER_NAME"] == "temporal"
    assert environment["TEMPORAL_TLS_REFRESH_INTERVAL"] == "1m"


def test_server_certificate_paths(compose: dict[str, Any]) -> None:
    service = compose["services"]["temporal"]
    assert "./certs/server:/certs:ro" in service["volumes"]
    environment = service["environment"]
    for prefix in ("SERVER", "FRONTEND"):
        assert environment[f"TEMPORAL_TLS_{prefix}_CERT"] == "/certs/server.pem"
        assert environment[f"TEMPORAL_TLS_{prefix}_KEY"] == "/certs/server-key.pem"


def test_ui_is_read_only_and_verifies_the_server(compose: dict[str, Any]) -> None:
    ui = compose["services"]["ui"]
    assert "./certs/ui-client:/certs:ro" in ui["volumes"]
    environment = ui["environment"]
    assert environment["TEMPORAL_ADDRESS"] == "temporal:7233"
    assert environment["TEMPORAL_DISABLE_WRITE_ACTIONS"] == "true"
    assert environment["TEMPORAL_TLS_SERVER_NAME"] == "temporal"
    assert environment["TEMPORAL_TLS_ENABLE_HOST_VERIFICATION"] == "true"
    assert environment["TEMPORAL_TLS_CA"] == "/certs/ca.pem"
    assert environment["TEMPORAL_TLS_CERT"] == "/certs/client.pem"
    assert environment["TEMPORAL_TLS_KEY"] == "/certs/client-key.pem"


def test_ui_proxy_terminates_tls_in_front_of_the_ui(compose: dict[str, Any]) -> None:
    proxy = compose["services"]["ui-tls"]
    assert "./ui-tls.conf:/etc/nginx/conf.d/default.conf:ro" in proxy["volumes"]
    assert "./certs/ui-proxy:/etc/nginx/certs:ro" in proxy["volumes"]
    assert proxy["healthcheck"]["test"] == ["CMD", "nginx", "-t"]
    config = (APP / "ui-tls.conf").read_text()
    assert "listen 8443 ssl;" in config
    assert "ssl_certificate /etc/nginx/certs/server.pem;" in config
    assert "ssl_certificate_key /etc/nginx/certs/server-key.pem;" in config
    assert "proxy_pass http://ui:8080;" in config


def test_sidecar_forwards_the_two_services(compose: dict[str, Any]) -> None:
    sidecar = compose["services"]["ts"]
    assert sidecar["environment"]["TS_SERVE_CONFIG"] == "/config/serve.json"
    assert "./serve.json:/config/serve.json:ro" in sidecar["volumes"]
    services = json.loads((APP / "serve.json").read_text())["Services"]
    forwards = {
        port: rule["TCPForward"]
        for service in services.values()
        for port, rule in service["TCP"].items()
    }
    assert forwards == {"7233": "temporal:7233", "443": "ui-tls:8443"}


def test_server_serves_metrics_and_sends_traces_to_alloy(
    compose: dict[str, Any],
) -> None:
    environment = compose["services"]["temporal"]["environment"]
    assert environment["PROMETHEUS_ENDPOINT"] == "0.0.0.0:8000"
    assert environment["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://alloy:4318"


def test_alloy_collects_the_project_telemetry(compose: dict[str, Any]) -> None:
    alloy = compose["services"]["alloy"]
    assert alloy["image"].startswith("grafana/alloy:")
    assert alloy["mem_limit"] == "256m"
    assert alloy["cap_drop"] == ["ALL"]
    assert "./alloy.alloy:/etc/alloy/alloy.alloy:ro" in alloy["volumes"]
    assert "/var/run/docker.sock:/var/run/docker.sock:ro" in alloy["volumes"]
    assert alloy["command"][:2] == ["run", "/etc/alloy/alloy.alloy"]
    assert "--stability.level=public-preview" in alloy["command"]
    assert alloy["environment"]["TEMPORAL_OTLP_ENDPOINT"]
    config = (APP / "alloy.alloy").read_text()
    assert '"temporal:8000"' in config
    assert "loki.source.docker" in config
    assert "com.docker.compose.project=temporal" in config
    assert "otelcol.receiver.otlp" in config
    assert "otelcol.exporter.otlphttp" in config
    assert "otelcol.storage.file" in config
    queue = config.split('otelcol.storage.file "queue" {', 1)[1].split("}", 1)[0]
    assert "create_directory = true" in queue
    assert "sending_queue" in config
    assert "storage = otelcol.storage.file" in config
    for signal in ("metrics", "logs", "traces"):
        assert f"{signal} = [otelcol.exporter.otlphttp.stack.input]" in config


def test_alloy_scrapes_temporal_container_resources(compose: dict[str, Any]) -> None:
    alloy = compose["services"]["alloy"]
    assert alloy["cgroup"] == "host"
    assert "/sys/fs/cgroup:/sys/fs/cgroup:ro" in alloy["volumes"]
    config = (APP / "alloy.alloy").read_text()
    assert "prometheus.exporter.cadvisor.temporal.targets" in config
    assert 'source_labels = ["container_label_com_docker_compose_project"]' in config
    assert re.search(r'regex\s*=\s*"temporal"', config)
