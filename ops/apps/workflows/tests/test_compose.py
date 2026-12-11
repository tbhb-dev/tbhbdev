import os
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

COMPOSE = Path(__file__).parents[1] / "compose.yaml"
DIGEST = "sha256:" + "a" * 64
PINNED = re.compile(r"ghcr\.io/tbhb-dev/tbhbdev-workflows@sha256:[0-9a-f]{64}")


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
    image = compose["services"]["workflows"]["image"]
    if not PINNED.fullmatch(image):
        raise ValueError(f"image is not pinned by digest: {image}")
    return compose


def test_a_render_with_a_digest_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMAGE", f"ghcr.io/tbhb-dev/tbhbdev-workflows@{DIGEST}")
    assert set(render()["services"]) == {"workflows"}


@pytest.mark.parametrize(
    "image",
    [
        "ghcr.io/tbhb-dev/tbhbdev-workflows:1.2.3",
        f"ghcr.io/tbhb-dev/tbhbdev-workflows:1.2.3@{DIGEST}",
        "",
    ],
)
def test_a_render_without_a_digest_fails(
    monkeypatch: pytest.MonkeyPatch, image: str
) -> None:
    monkeypatch.setenv("IMAGE", image)
    with pytest.raises(ValueError):
        render()


def test_the_service_serves_for_the_http_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMAGE", f"ghcr.io/tbhb-dev/tbhbdev-workflows@{DIGEST}")
    service = render()["services"]["workflows"]
    assert service["command"] == ["serve"]


def test_the_listener_is_published_on_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMAGE", f"ghcr.io/tbhb-dev/tbhbdev-workflows@{DIGEST}")
    service = render()["services"]["workflows"]
    assert service["ports"] == ["127.0.0.1:8080:8080"]
