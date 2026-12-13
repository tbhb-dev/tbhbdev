# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check rendered rollout models with the repository's pinned Compose version."""

import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from tbhbops.deploy import model
from tbhbops.deploy.protocol import RefusalError, decode, mapping
lazy from tbhbops.deploy.config import Service

DIGEST = f"@sha256:{'0123456789abcdef' * 4}"
EVENTS_IMAGE = "ghcr.io/tbhb-dev/tbhbdev-events"


def _render(app: str, image: str | None) -> subprocess.CompletedProcess[bytes]:
    compose = Path(os.environ["TEST_SRCDIR"], os.environ["TBHB_COMPOSE"])
    return subprocess.run(
        [
            compose,
            "-f",
            f"ops/apps/{app}/compose.yaml",
            "--env-file",
            "/dev/null",
            "config",
            "--no-env-resolution",
            "--format",
            "json",
        ],
        env={} if image is None else {"IMAGE": image},
        capture_output=True,
        check=False,
        timeout=10,
    )


@pytest.mark.parametrize("app", ["api", "events"])
def test_compose_renders_pinned_and_hardened_service(app: str) -> None:
    image = f"ghcr.io/tbhb-dev/tbhbdev-{app}{DIGEST}"
    result = _render(app, image)
    assert result.returncode == 0, result.stderr.decode()
    rendered = mapping(decode(result.stdout))
    services = mapping(rendered["services"])
    assert set(services) == {app}
    service = mapping(services[app])
    assert service["image"] == image
    assert service["command"] == ["serve"]
    assert service["mem_limit"] == str(256 * 1024**2)
    assert service["cpus"] == 1
    assert service["pids_limit"] == 128
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert service["logging"] == {
        "driver": "journald",
        "options": {"tag": app},
    }


@pytest.mark.parametrize(
    ("app", "name", "published", "target"),
    [
        ("api", "api", "18080", 8080),
        ("bff-ios", "bff-ios", "18083", 8080),
        ("bff-web", "frontend", "18081", 8080),
        ("web", "web", "18082", 3000),
        ("bff-macos", "bff-macos", "18083", 8080),
    ],
)
def test_app_publishes_its_deploy_check_on_loopback(
    app: str, name: str, published: str, target: int
) -> None:
    result = _render(app, f"ghcr.io/tbhb-dev/tbhbdev-{name}{DIGEST}")
    assert result.returncode == 0, result.stderr.decode()
    rendered = mapping(decode(result.stdout))
    service = mapping(mapping(rendered["services"])[name])
    assert service["ports"] == [
        {
            "mode": "ingress",
            "host_ip": "127.0.0.1",
            "target": target,
            "published": published,
            "protocol": "tcp",
        }
    ]


def test_api_joins_postgres_and_keeps_its_default_network() -> None:
    result = _render("api", f"ghcr.io/tbhb-dev/tbhbdev-api{DIGEST}")
    assert result.returncode == 0, result.stderr.decode()
    rendered = mapping(decode(result.stdout))
    networks = mapping(rendered["networks"])
    assert mapping(networks["default"])["name"] == "api_default"
    postgres = mapping(networks["postgres"])
    assert postgres["name"] == "postgres_default"
    assert postgres["external"] is True
    service = mapping(mapping(rendered["services"])["api"])
    assert set(mapping(service["networks"])) == {"default", "postgres"}
    assert service["runtime"] == "runc"


@pytest.mark.parametrize("suffix", [DIGEST, ":latest", "@sha256:bad"])
def test_compose_receiver_checks_the_events_image_digest(
    deploy_service: Service, suffix: str
) -> None:
    allowed = replace(deploy_service, name="events", images=(EVENTS_IMAGE,))
    result = _render("events", EVENTS_IMAGE + suffix)
    assert result.returncode == 0, result.stderr.decode()
    rendered = decode(result.stdout)
    if suffix == DIGEST:
        model.validate(rendered, allowed)
    else:
        with pytest.raises(RefusalError, match=r"^image digest$"):
            model.validate(rendered, allowed)


@pytest.mark.parametrize("app", ["api", "events"])
@pytest.mark.parametrize("image", [None, ""])
def test_compose_requires_image(app: str, image: str | None) -> None:
    result = _render(app, image)
    assert result.returncode != 0
    assert b"required variable IMAGE" in result.stderr
