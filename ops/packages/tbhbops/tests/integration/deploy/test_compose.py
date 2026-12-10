# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check the API rollout model with the deployment receiver's Compose version."""

import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from tbhbops.deploy import model
from tbhbops.deploy.protocol import RefusalError, decode, mapping
lazy from tbhbops.deploy.config import Service

API_IMAGE = "localhost/api"
DIGEST_IMAGE = f"{API_IMAGE}@sha256:{'0123456789abcdef' * 4}"


@pytest.fixture
def api_service(deploy_service: Service) -> Service:
    return replace(deploy_service, name="api", images=(API_IMAGE,))


def _render(image: str | None) -> subprocess.CompletedProcess[bytes]:
    compose = Path(os.environ["TEST_SRCDIR"], os.environ["TBHB_COMPOSE"])
    return subprocess.run(
        [
            compose,
            "-p",
            "api",
            "-f",
            "ops/apps/api/compose.yaml",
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


def test_api_compose_renders_pinned_and_hardened_service(api_service: Service) -> None:
    result = _render(DIGEST_IMAGE)
    assert result.returncode == 0, result.stderr.decode()
    rendered = mapping(decode(result.stdout))
    model.validate(rendered, api_service)
    services = mapping(rendered["services"])
    assert set(services) == {"api"}
    api = mapping(services["api"])
    assert api["image"] == DIGEST_IMAGE
    assert api["command"] == ["serve"]
    assert api["mem_limit"] == str(256 * 1024**2)
    assert api["cpus"] == 1
    assert api["pids_limit"] == 128
    assert api["read_only"] is True
    assert api["cap_drop"] == ["ALL"]
    assert api["security_opt"] == ["no-new-privileges:true"]
    assert api["logging"] == {"driver": "journald", "options": {"tag": "api"}}


@pytest.mark.parametrize("image", [f"{API_IMAGE}:latest", f"{API_IMAGE}@sha256:bad"])
def test_api_compose_receiver_rejects_images_without_digests(
    api_service: Service, image: str
) -> None:
    result = _render(image)
    assert result.returncode == 0, result.stderr.decode()
    with pytest.raises(RefusalError, match=r"^image digest$"):
        model.validate(decode(result.stdout), api_service)


@pytest.mark.parametrize("image", [None, ""])
def test_api_compose_requires_image(image: str | None) -> None:
    result = _render(image)
    assert result.returncode != 0
    assert b"required variable IMAGE" in result.stderr
