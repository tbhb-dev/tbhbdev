"""Check the host Alloy role: the alloy Compose project, its scrape and its signal paths."""

import re
from pathlib import Path

import jinja2
import yaml

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "host_alloy"
INPUTS = {
    "ansible_managed": "Ansible managed",
    "host_alloy_environment": "prd",
    "host_alloy_container_id": 473,
    "host_alloy_memory": "256m",
    "host_alloy_temporal_instance": "temporal-prd",
    "host_alloy_postgres_instance": "postgres-prd",
    "host_alloy_mimir_otlp_endpoint": "https://mimir.example.invalid/otlp",
    "host_alloy_loki_otlp_endpoint": "https://loki.example.invalid/otlp",
    "host_alloy_tempo_otlp_endpoint": "https://tempo.example.invalid",
}


def _render(name: str) -> str:
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.globals["lookup"] = lambda _plugin, _name: "config"
    environment.filters["hash"] = lambda value, _algorithm: f"sha-{len(value)}"
    template = (ROLE / "templates" / name).read_text(encoding="utf-8")
    return environment.from_string(template).render(**INPUTS)


def test_project_joins_the_data_networks_without_publishing_a_port() -> None:
    project = yaml.safe_load(_render("compose.yaml.j2"))
    service = project["services"]["alloy"]
    assert project["name"] == "alloy"
    assert service["networks"] == ["temporal", "postgres_default"]
    assert project["networks"]["temporal"] == {"external": True}
    assert project["networks"]["postgres_default"] == {"external": True}
    assert "ports" not in service
    assert "ALLOY_CONFIG_SHA256" in service["environment"]


def test_container_is_hardened() -> None:
    service = yaml.safe_load(_render("compose.yaml.j2"))["services"]["alloy"]
    assert service["cap_drop"] == ["ALL"]
    assert service["user"] == "473:473"
    assert service["mem_limit"] == "256m"
    assert service["security_opt"] == ["no-new-privileges:true"]


def test_temporal_is_scraped_with_the_production_instance() -> None:
    config = _render("config.alloy.j2")
    assert '"__address__" = "temporal:8000"' in config
    assert '"instance" = "temporal-prd"' in config


def test_postgres_and_pgbouncer_exporters_are_scraped() -> None:
    config = _render("config.alloy.j2")
    assert '"__address__" = "pg-exporter:9187"' in config
    assert '"__address__" = "pgbouncer-exporter:9127"' in config
    assert config.count('"instance" = "postgres-prd"') == 2


def test_otlp_and_container_logs_reach_the_stack_with_the_environment() -> None:
    project = yaml.safe_load(_render("compose.yaml.j2"))
    service = project["services"]["alloy"]
    config = _render("config.alloy.j2")
    assert 'endpoint = "0.0.0.0:4317"' in config
    assert 'endpoint = "0.0.0.0:4318"' in config
    assert 'discovery.docker "local"' in config
    assert 'loki.source.docker "local"' in config
    assert "/var/run/docker.sock:/var/run/docker.sock:ro" in service["volumes"]
    assert service["environment"]["ALLOY_ENVIRONMENT"] == "prd"
    assert 'key    = "environment"' in config
    for signal, backend in (
        ("metrics", "mimir"),
        ("logs", "loki"),
        ("traces", "tempo"),
    ):
        assert re.search(
            rf"{signal}\s*= \[otelcol\.exporter\.otlphttp\.{backend}\.input\]", config
        )
        assert service["environment"][f"ALLOY_{backend.upper()}_OTLP_ENDPOINT"]


def test_play_runs_the_role_on_the_placeholder_group() -> None:
    play = yaml.safe_load((ANSIBLE / "playbooks" / "host-alloy.yml").read_text())[0]
    assert play["hosts"] == "host_alloy"
    assert play["roles"] == ["host_alloy"]
