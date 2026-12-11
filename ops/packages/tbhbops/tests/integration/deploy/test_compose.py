# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check rollout models with the deployment receiver's Compose version."""

import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from tbhbops.deploy import model
from tbhbops.deploy.protocol import RefusalError, decode, mapping
lazy from tbhbops.deploy.config import Service


@pytest.fixture(params=["api", "events"])
def rollout_service(deploy_service: Service, request: pytest.FixtureRequest) -> Service:
    return replace(
        deploy_service,
        name=request.param,
        images=(f"ghcr.io/tbhb-dev/tbhbdev-{request.param}",),
    )


def _render(service: Service, image: str | None) -> subprocess.CompletedProcess[bytes]:
    compose = Path(os.environ["TEST_SRCDIR"], os.environ["TBHB_COMPOSE"])
    return subprocess.run(
        [
            compose,
            "-p",
            service.name,
            "-f",
            f"ops/apps/{service.name}/compose.yaml",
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


def test_compose_renders_pinned_and_hardened_service(rollout_service: Service) -> None:
    image = f"{rollout_service.images[0]}@sha256:{'0123456789abcdef' * 4}"
    result = _render(rollout_service, image)
    assert result.returncode == 0, result.stderr.decode()
    rendered = mapping(decode(result.stdout))
    model.validate(rendered, rollout_service)
    services = mapping(rendered["services"])
    assert set(services) == {rollout_service.name}
    service = mapping(services[rollout_service.name])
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
        "options": {"tag": rollout_service.name},
    }


@pytest.mark.parametrize("suffix", [":latest", "@sha256:bad"])
def test_compose_receiver_rejects_images_without_digests(
    rollout_service: Service, suffix: str
) -> None:
    result = _render(rollout_service, rollout_service.images[0] + suffix)
    assert result.returncode == 0, result.stderr.decode()
    with pytest.raises(RefusalError, match=r"^image digest$"):
        model.validate(decode(result.stdout), rollout_service)


@pytest.mark.parametrize("image", [None, ""])
def test_compose_requires_image(rollout_service: Service, image: str | None) -> None:
    result = _render(rollout_service, image)
    assert result.returncode != 0
    assert b"required variable IMAGE" in result.stderr


DB_IMAGE = "ghcr.io/tbhb-dev/tbhbdev-db"
DB_URL = "postgres://factory_owner@postgres.example:5432/factory"
DB_DIGEST = f"{DB_IMAGE}@sha256:{'0123456789abcdef' * 4}"


def _render_db(
    service: Service, directory: Path, image: str, *, env_file: bool = True
) -> subprocess.CompletedProcess[bytes]:
    if env_file:
        (directory / "rollout.env").write_text(f"DATABASE_URL={DB_URL}\n")
    compose = Path(os.environ["TEST_SRCDIR"], os.environ["TBHB_COMPOSE"])
    return subprocess.run(
        [
            compose,
            "-p",
            "db",
            "-f",
            "ops/apps/db/compose.yaml",
            "--project-directory",
            directory,
            "--env-file",
            "/dev/null",
            "config",
            "--format",
            "json",
        ],
        env={"IMAGE": image},
        capture_output=True,
        check=False,
        timeout=10,
    )


@pytest.fixture
def db_service(deploy_service: Service) -> Service:
    return replace(deploy_service, name="db", images=(DB_IMAGE,))


def test_db_compose_migrates_before_it_checks(
    db_service: Service, tmp_path: Path
) -> None:
    result = _render_db(db_service, tmp_path, DB_DIGEST)
    assert result.returncode == 0, result.stderr.decode()
    rendered = mapping(decode(result.stdout))
    model.validate(rendered, db_service)
    services = mapping(rendered["services"])
    assert set(services) == {"migrate", "check"}
    migrate, check = (mapping(services[name]) for name in ("migrate", "check"))
    assert migrate["command"] == ["migrate", "up"]
    assert check["command"] == ["check"]
    assert "depends_on" not in migrate
    assert check["depends_on"] == {
        "migrate": {"condition": "service_completed_successfully", "required": True}
    }
    for service in (migrate, check):
        assert service["image"] == DB_DIGEST
        assert service["environment"] == {"DATABASE_URL": DB_URL}
        assert service["mem_limit"] == str(256 * 1024**2)
        assert service["cpus"] == 1
        assert service["pids_limit"] == 128
        assert service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert service["security_opt"] == ["no-new-privileges:true"]
        assert service["restart"] == "no"


def test_db_compose_fails_without_the_environment_file(
    db_service: Service, tmp_path: Path
) -> None:
    result = _render_db(db_service, tmp_path, DB_DIGEST, env_file=False)
    assert result.returncode != 0
    assert b"rollout.env" in result.stderr


@pytest.mark.parametrize("suffix", [":latest", "@sha256:bad"])
def test_db_compose_receiver_rejects_images_without_digests(
    db_service: Service, tmp_path: Path, suffix: str
) -> None:
    result = _render_db(db_service, tmp_path, DB_IMAGE + suffix)
    assert result.returncode == 0, result.stderr.decode()
    with pytest.raises(RefusalError, match=r"^image digest$"):
        model.validate(decode(result.stdout), db_service)
