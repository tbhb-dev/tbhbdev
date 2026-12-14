# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check upstream container pins in the shipped Compose projects and role defaults."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).absolute().parents[2]
CACHE = re.compile(
    r"(?:\$\{REGISTRY_CACHE_HOST:\?[^}]+\}|\{\{ registry_cache_host \}\})"
    r"/cache/(?:dockerhub|ghcr|quay|gcr)/[^@\s]+@sha256:[0-9a-f]{64}"
)
# The projects supply their own release images at deployment time, Postgres is
# built on the host, and starting the cache itself requires bootstrap images.
NON_UPSTREAM_PULLS = {
    "ops/apps/api/compose.yaml": {
        "${IMAGE:?Set IMAGE to the API image pinned by SHA-256 digest}"
    },
    "ops/apps/bff-ios/compose.yaml": {
        "${IMAGE:?Set IMAGE to the iOS BFF image pinned by SHA-256 digest}"
    },
    "ops/apps/bff-macos/compose.yaml": {
        "${IMAGE:?Set IMAGE to the macOS BFF image pinned by SHA-256 digest}"
    },
    "ops/apps/bff-web/compose.yaml": {
        "${IMAGE:?Set IMAGE to the web BFF image pinned by SHA-256 digest}"
    },
    "ops/apps/db/compose.yaml": {
        "${IMAGE:?Set IMAGE to the db image pinned by SHA-256 digest}"
    },
    "ops/apps/dispatcher/compose.yaml": {
        "${IMAGE:?Set IMAGE to the dispatcher image pinned by SHA-256 digest}"
    },
    "ops/apps/events/compose.yaml": {
        "${IMAGE:?Set IMAGE to the events image pinned by SHA-256 digest}"
    },
    "ops/apps/github-metrics/compose.yaml": {
        "${IMAGE:?Set IMAGE to the github-metrics image pinned by SHA-256 digest}"
    },
    "ops/apps/postgres/compose.yaml": {"shared-postgres:19"},
    "ops/apps/registry/compose.yaml.j2": {
        "${registry_tailscale_image}",
        "${registry_zot_image}",
        "${registry_lego_image}",
    },
    "ops/apps/web/compose.yaml": {
        "${IMAGE:?Set IMAGE to the web image pinned by SHA-256 digest}"
    },
    "ops/apps/workflows/compose.yaml": {
        "${IMAGE:?Set IMAGE to the workflows image pinned by SHA-256 digest}"
    },
    "factory/metrics/deploy/compose.yaml": {
        "${GITHUB_METRICS_IMAGE:?start with deploy/up.sh, which sets the image digest}",
    },
}


def test_compose_upstream_images_use_cache_and_digest() -> None:
    failures = []
    for folder in ("ops/apps", "ops/o11y", "factory/metrics/deploy"):
        for path in sorted((ROOT / folder).rglob("*compose*.y*ml*")):
            name = path.relative_to(ROOT).as_posix()
            content = path.read_text()
            if path.suffix == ".j2":
                content = re.sub(r"\{\{ (\w+)[^{}]* \}\}", r"${\1}", content)
            for service in yaml.safe_load(content).get("services", {}).values():
                if "image" in service:
                    image = service["image"]
                    if image not in NON_UPSTREAM_PULLS.get(
                        name, ()
                    ) and not CACHE.fullmatch(image):
                        failures.append(f"{name}: {image}")
    assert not failures, "\n".join(failures)


def test_role_upstream_images_use_cache_and_digest() -> None:
    for role in ("actions_runner_pool", "docker_engine"):
        path = ROOT / "ops/ansible/roles" / role / "defaults/main.yml"
        defaults = yaml.safe_load(path.read_text())
        for name, value in defaults.items():
            if name.endswith("_image") and value:
                assert CACHE.fullmatch(value), f"{path}: {name}: {value}"
