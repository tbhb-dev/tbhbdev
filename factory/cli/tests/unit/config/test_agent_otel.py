"""The agent config `[otel]` table names where runs export telemetry."""

import pytest

from tbhbdev.config import agent as config
from tbhbdev.support.model import Invalid
from tbhbdev.testing.builders.agent_table import GOOD, NON_BLANK
lazy from tbhbdev.support.json import Json

OTEL_SHAPE = "must be an http or https URL with no credentials, path, query or fragment"
OTEL_UNLISTED = "host must be listed in [agent.sandbox] network_domains"
OTEL_HOST = "otlp.example.net"


def with_otel(table: Json) -> Json:
    sandbox = GOOD["sandbox"]
    assert isinstance(sandbox, dict)
    return GOOD | {
        "sandbox": sandbox | {"network_domains": [OTEL_HOST]},
        "otel": table,
    }


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://otlp.example.net",
        "http://otlp.example.net/",
        "http://otlp.example.net:4318",
        "http://otlp.example.net:4318/",
        "https://otlp.example.net:4318",
        "https://otlp.example.net/",
        "https://otlp.example.net:65535",
        "https://otlp.example.net:1",
    ],
)
def test_otel_endpoint(endpoint: str) -> None:
    parsed = config.parse(with_otel({"endpoint": endpoint}))
    assert parsed.otel_endpoint == endpoint
    assert config.parse(GOOD).otel_endpoint is None


@pytest.mark.parametrize(
    ("table", "reason"),
    [
        ({"endpoint": "ftp://otlp.example.net"}, OTEL_SHAPE),
        ({"endpoint": "http://user:pw@otlp.example.net"}, OTEL_SHAPE),
        ({"endpoint": "http://otlp.example.net/token"}, OTEL_SHAPE),
        ({"endpoint": "http://otlp.example.net/?k=v"}, OTEL_SHAPE),
        ({"endpoint": "http://otlp.example.net/#f"}, OTEL_SHAPE),
        ({"endpoint": "http://otlp.example.net:65536"}, OTEL_SHAPE),
        ({"endpoint": "http://otlp.example.net\n"}, OTEL_SHAPE),
        ({"endpoint": "http://collector.example"}, OTEL_UNLISTED),
        ({"endpoint": "http://otlp.example.net.other.example"}, OTEL_UNLISTED),
        ({"endpoint": "https://user:pw@otlp.example.net"}, OTEL_SHAPE),
        ({"endpoint": "https://user@otlp.example.net"}, OTEL_SHAPE),
        ({"endpoint": "https://:pw@otlp.example.net"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net/token"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net/a b"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net/a\x00b"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net/a\x01b"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net/a\x7fb"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net/\u00e9"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net:abc"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net:99999"}, OTEL_SHAPE),
        ({"endpoint": 'https://otlp.example.net/a"b'}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net/a\\b"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net/?k=v"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net/#f"}, OTEL_SHAPE),
        ({"endpoint": "https://u:p@[::1"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net:65536"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net:0"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net:00080"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net:080"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net:"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net:123456"}, OTEL_SHAPE),
        ({"endpoint": "https://OTLP.example.net"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net\n"}, OTEL_SHAPE),
        ({"endpoint": "https://otlp.example.net//"}, OTEL_SHAPE),
        ({"endpoint": " https://otlp.example.net"}, OTEL_SHAPE),
        ({"endpoint": "https://other.example.net"}, OTEL_UNLISTED),
        ({"endpoint": 1}, NON_BLANK),
        ({}, "is required"),
    ],
)
def test_otel_endpoint_refuses_invalid_values(table: Json, reason: str) -> None:
    with pytest.raises(Invalid) as caught:
        config.parse(with_otel(table))
    assert str(caught.value) == f"[agent.otel] endpoint {reason}"


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_otel_endpoint_error_never_quotes_the_credential(scheme: str) -> None:
    with pytest.raises(Invalid) as caught:
        config.parse(with_otel({"endpoint": f"{scheme}://user:hunter2@[::1"}))
    assert "hunter2" not in str(caught.value)


def test_otel_endpoint_needs_a_network_domain() -> None:
    with pytest.raises(Invalid) as caught:
        config.parse(GOOD | {"otel": {"endpoint": "https://otlp.example.net"}})
    assert str(caught.value) == (
        "[agent.otel] endpoint host must be listed in [agent.sandbox] network_domains"
    )


def test_otel_refuses_other_keys() -> None:
    with pytest.raises(Invalid) as caught:
        config.parse(with_otel({"endpoint": "https://otlp.example.net", "x": 1}))
    assert str(caught.value) == "[agent.otel] x not recognized"
