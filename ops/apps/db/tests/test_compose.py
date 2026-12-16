import os
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

COMPOSE = Path(__file__).parents[1] / "compose.yaml"
DIGEST = "sha256:" + "a" * 64
PINNED = re.compile(r"ghcr\.io/tbhb-dev/tbhbdev-db@sha256:[0-9a-f]{64}")


def render() -> dict[str, Any]:
    """Interpolate IMAGE the way Compose does, and refuse a reference with a tag."""
    text = COMPOSE.read_text()

    def substitute(match: re.Match[str]) -> str:
        value = os.environ.get(match["name"])
        if not value:
            raise ValueError(match["message"])
        return value

    text = re.sub(r"\$\{(?P<name>\w+):\?(?P<message>[^}]*)\}", substitute, text)
    compose = yaml.safe_load(text)
    for service in compose["services"].values():
        if not PINNED.fullmatch(service["image"]):
            raise ValueError(f"image is not pinned by digest: {service['image']}")
    return compose


def test_a_render_with_a_digest_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMAGE", f"ghcr.io/tbhb-dev/tbhbdev-db@{DIGEST}")
    assert set(render()["services"]) == {"db", "check"}


@pytest.mark.parametrize(
    "image",
    [
        "ghcr.io/tbhb-dev/tbhbdev-db:1.2.3",
        f"ghcr.io/tbhb-dev/tbhbdev-db:1.2.3@{DIGEST}",
        "",
    ],
)
def test_a_render_without_a_digest_fails(
    monkeypatch: pytest.MonkeyPatch, image: str
) -> None:
    monkeypatch.setenv("IMAGE", image)
    with pytest.raises(ValueError):
        render()


def test_migrate_up_runs_before_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMAGE", f"ghcr.io/tbhb-dev/tbhbdev-db@{DIGEST}")
    services = render()["services"]
    assert services["db"]["command"] == ["migrate", "up"]
    assert services["check"]["command"] == ["check"]
    assert services["check"]["depends_on"] == {
        "db": {"condition": "service_completed_successfully"}
    }


def test_services_reach_postgres_directly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMAGE", f"ghcr.io/tbhb-dev/tbhbdev-db@{DIGEST}")
    compose = render()
    assert compose["networks"]["postgres"] == {
        "name": "postgres_default",
        "external": True,
    }
    for service in compose["services"].values():
        assert service["networks"] == ["postgres"]


def test_services_run_under_runc_to_resolve_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Under runsc the services cannot use Docker's embedded resolver, so the
    # postgres name in DATABASE_URL would not resolve (database-040).
    monkeypatch.setenv("IMAGE", f"ghcr.io/tbhb-dev/tbhbdev-db@{DIGEST}")
    runtimes = {name: s["runtime"] for name, s in render()["services"].items()}
    assert runtimes == {"db": "runc", "check": "runc"}


def test_check_mounts_factory_app_database_url_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("IMAGE", f"ghcr.io/tbhb-dev/tbhbdev-db@{DIGEST}")
    compose = render()
    services = compose["services"]
    assert "secrets" not in services["db"]
    check = services["check"]
    assert check["environment"] == ["APP_DATABASE_URL_FILE=/run/secrets/database_url"]
    assert check["secrets"] == [
        {
            "source": "database_url",
            "target": "database_url",
            "uid": "65532",
            "gid": "65532",
            "mode": 0o400,
        }
    ]
    assert compose["secrets"]["database_url"] == {
        "file": "${DB_APP_DATABASE_URL_FILE:-./.secrets/database_url}"
    }
