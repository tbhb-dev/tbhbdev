# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check the telemetry paths in the host Alloy configuration."""

import re
from pathlib import Path

import pytest

CONFIG = Path(__file__).parents[1] / "config.alloy"


@pytest.fixture
def config() -> str:
    return CONFIG.read_text(encoding="utf-8")


def test_docker_discovery_feeds_logs_and_exporter_scrapes(config: str) -> None:
    assert 'discovery.docker "local"' in config
    assert 'host = "unix:///var/run/docker.sock"' in config
    assert 'loki.source.docker "local"' in config
    assert 'prometheus.scrape "exporters"' in config
    assert re.search(r"targets\s*= discovery\.docker\.local\.targets", config)
    for target in (
        "postgres;postgres-exporter;9187",
        "postgres;pgbouncer-exporter;9127",
        "temporal;temporal;8000",
    ):
        assert target in config
    assert re.search(r'replacement\s*= "prometheus\.scrape\.\$1"', config)


def test_otlp_and_local_telemetry_reach_the_three_backends(config: str) -> None:
    assert 'otelcol.receiver.otlp "local"' in config
    assert 'sys.env("ALLOY_OTLP_GRPC_ADDRESS"), "127.0.0.1:4317"' in config
    assert 'key    = "environment"' in config
    assert '"ALLOY_ENVIRONMENT"' in config
    for signal, backend in (
        ("metrics", "mimir"),
        ("logs", "loki"),
        ("traces", "tempo"),
    ):
        assert re.search(
            rf"{signal}\s*= \[otelcol\.processor\.attributes\.environment\.input\]",
            config,
        )
        assert re.search(
            rf"{signal}\s*= \[otelcol\.exporter\.otlphttp\.{backend}\.input\]", config
        )
        assert f'otelcol.exporter.otlphttp "{backend}"' in config
    assert config.count("storage = otelcol.storage.file.queue.handler") == 3
