import os
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

COMPOSE = Path(__file__).parents[1] / "compose.yaml"
DIGEST = "sha256:" + "a" * 64
IMAGE = f"ghcr.io/tbhb-dev/tbhbdev-github-metrics@{DIGEST}"
PINNED = re.compile(r"ghcr\.io/tbhb-dev/tbhbdev-github-metrics@sha256:[0-9a-f]{64}")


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


@pytest.fixture(autouse=True)
def repositories(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TBHBDEV_GITHUB_METRICS_REPOSITORIES", "example/*")


def test_a_render_with_a_digest_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMAGE", IMAGE)
    assert set(render()["services"]) == {"github-metrics"}


@pytest.mark.parametrize(
    "image",
    [
        "ghcr.io/tbhb-dev/tbhbdev-github-metrics:1.2.3",
        f"ghcr.io/tbhb-dev/tbhbdev-github-metrics:1.2.3@{DIGEST}",
        "",
    ],
)
def test_a_render_without_a_digest_fails(
    monkeypatch: pytest.MonkeyPatch, image: str
) -> None:
    monkeypatch.setenv("IMAGE", image)
    with pytest.raises(ValueError):
        render()


def test_the_service_is_hardened_and_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMAGE", IMAGE)
    service = render()["services"]["github-metrics"]
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert {"mem_limit", "cpus", "pids_limit"} <= set(service)
    assert service["logging"]["driver"] == "journald"
    assert service["logging"]["options"]["tag"] == "github-metrics"


def test_the_repository_scope_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMAGE", IMAGE)
    monkeypatch.delenv("TBHBDEV_GITHUB_METRICS_REPOSITORIES")
    with pytest.raises(ValueError):
        render()
