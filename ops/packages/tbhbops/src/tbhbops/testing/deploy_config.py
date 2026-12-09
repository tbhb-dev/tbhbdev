"""Reviewed host allow-list document and the service fixture built from it."""

import pytest

from tbhbops.deploy import config
from tbhbops.deploy.protocol import Json


def document() -> dict[str, Json]:
    return {
        "format": 1,
        "service": "o11y",
        "root": "/srv/o11y",
        "compose_file": "compose.yaml",
        "compose_env_file": "compose.env",
        "min_free_gib": 8,
        "max_stream_mib": 64,
        "runc_exceptions": [],
        "images": ["registry.example/web"],
        "ro_binds": [],
        "init": ["/opt/tbhb-deploy/current/bin/tbhbops", "o11y", "init"],
        "health": {
            "timeout_s": 10,
            "services": ["web"],
            "probes": [{"service": "web", "argv": ["true"]}],
        },
        "ports": [{"host_ip": "127.0.0.1", "port": 8080, "protocol": "tcp"}],
        "networks": [{"key": "default", "subnet": "203.0.113.32/27"}],
        "secrets": [
            {
                "name": "token",
                "op": "op:\x2f/o11y/item/field",
                "target": "data/secrets/token",
                "mode": 256,
                "uid": 0,
                "gid": 0,
            }
        ],
    }


@pytest.fixture
def deploy_service() -> config.Service:
    return config.service(document(), "o11y")
