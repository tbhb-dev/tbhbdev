# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import subprocess
import time
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

APP = Path(__file__).parents[1]
IMMUTABLE = "public, max-age=31536000, immutable"
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'self'; img-src https://avatars.githubusercontent.com",
}


@pytest.fixture
def sites_yaml(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    """Supply the same inventory file the deployment role reads."""
    domain = f"{request.param}.example.invalid"
    source = tmp_path / "sites.yaml"
    source.write_text(
        f"sites:\n"
        f"  - {{name: web, host: {domain}, spa: true}}\n"
        f"  - {{name: docs, host: docs.{domain}, spa: false}}\n"
    )
    return source


@pytest.fixture
def caddyfile(sites_yaml: Path) -> str:
    environment = Environment(
        loader=FileSystemLoader(APP),
        undefined=StrictUndefined,
        trim_blocks=True,
        autoescape=False,  # nosec B701: Caddyfile configuration
    )
    return environment.get_template("Caddyfile.j2").render(
        caddy_inventory=yaml.safe_load(sites_yaml.read_text())
    )


@pytest.mark.parametrize("sites_yaml", ["dqt", "prd"], indirect=True)
def test_render_environment(caddyfile: str, sites_yaml: Path) -> None:
    assert "admin off" in caddyfile
    assert "auto_https off" in caddyfile
    sites = yaml.safe_load(sites_yaml.read_text())["sites"]
    for site in sites:
        address = f"http://{site['host']}:8080 {{"
        assert address in caddyfile
        site_config = caddyfile.split(address, 1)[1].split("\n}", 1)[0]
        assert f"root * /sites/{site['name']}/current" in site_config
        for name, value in SECURITY_HEADERS.items():
            assert site_config.count(name) == 1
            assert (
                f'{name} "{value}"' in site_config or f"{name} {value}" in site_config
            )
        assert "header @index Cache-Control no-cache" in site_config
        assert "header /version.json Cache-Control no-cache" in site_config
        assert f'Cache-Control "{IMMUTABLE}"' in site_config
    assert caddyfile.count("try_files {path} /index.html") == 1


def test_compose_is_read_only_and_internal() -> None:
    compose = yaml.safe_load((APP / "compose.yaml").read_text())
    assert list(compose["services"]) == ["caddy"]
    service = compose["services"]["caddy"]
    assert service["read_only"] is True
    assert service["user"] == "65532:65532"
    assert service["cap_drop"] == ["ALL"]
    assert "cap_add" not in service
    assert "ports" not in service
    assert service["networks"] == ["web-ingress"]
    assert compose["networks"]["web-ingress"]["external"] is True
    assert "caddy-sites:/sites:ro" in service["volumes"]
    assert compose["volumes"]["caddy-sites"]["external"] is True


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(  # nosec B603: Docker with test-owned names and inputs
        ["docker", *args], check=False, capture_output=True, text=True, timeout=120
    )
    if check:
        assert result.returncode == 0, result.stderr
    return result


@pytest.mark.parametrize("sites_yaml", ["dqt"], indirect=True)
def test_container_serves_the_shared_volume(
    caddyfile: str, tmp_path: Path, sites_yaml: Path
) -> None:
    project = f"caddy-test-{uuid4().hex[:12]}"
    domain = yaml.safe_load(sites_yaml.read_text())["sites"][0]["host"]
    version_json = '{"version":"fixture"}'
    (tmp_path / "Caddyfile").write_text(caddyfile + "\n")
    compose = tmp_path / "compose.yaml"
    compose.write_text(
        (APP / "compose.yaml")
        .read_text()
        .replace(
            "${REGISTRY_CACHE_HOST:?Set REGISTRY_CACHE_HOST}/cache/dockerhub/",
            "docker.io/",
        )
    )
    override = tmp_path / "override.yaml"
    override.write_text(
        f"networks: {{web-ingress: {{name: {project}}}}}\n"
        f"volumes: {{caddy-sites: {{name: {project}}}}}\n"
    )
    command = ("compose", "-p", project, "-f", str(compose), "-f", str(override))
    image = yaml.safe_load(compose.read_text())["services"]["caddy"]["image"]

    def request(host: str, path: str) -> subprocess.CompletedProcess[str]:
        return _docker(
            *command,
            "exec",
            "-T",
            "caddy",
            "wget",
            "-S",
            "-O",
            "-",
            "--header",
            f"Host: {host}",
            f"http://caddy:8080{path}",
            check=False,
        )

    try:
        _docker("network", "create", project)
        _docker("volume", "create", project)
        _docker(
            "run",
            "--rm",
            "--network",
            "none",
            "-v",
            f"{project}:/sites",
            "--entrypoint",
            "sh",
            image,
            "-ec",
            "mkdir -p /sites/web/current/assets /sites/docs/current; "
            "echo web > /sites/web/current/index.html; "
            "echo docs > /sites/docs/current/index.html; "
            f"echo '{version_json}' > /sites/web/current/version.json; "
            "echo hashed > /sites/web/current/assets/app-deadbeef.js; "
            "echo stable > /sites/web/current/assets/app.js",
        )
        _docker(*command, "up", "--detach", "--wait")
        for _ in range(30):
            response = request(domain, "/")
            if response.returncode == 0:
                break
            time.sleep(1)
        assert response.stdout.strip() == "web", response.stderr
        assert "cache-control: no-cache" in response.stderr.lower()
        for host, path, body, cache in [
            (domain, "/index.html", "web", "no-cache"),
            (domain, "/version.json", version_json, "no-cache"),
            (domain, "/client/route", "web", "no-cache"),
            (domain, "/assets/app-deadbeef.js", "hashed", IMMUTABLE),
            (domain, "/assets/missing-deadbeef.js", "web", "no-cache"),
            (domain, "/assets/app.js", "stable", ""),
            (f"docs.{domain}", "/", "docs", "no-cache"),
        ]:
            response = request(host, path)
            assert response.returncode == 0, response.stderr
            assert response.stdout.strip() == body
            for name, value in SECURITY_HEADERS.items():
                assert f"{name}: {value}" in response.stderr
            headers = response.stderr.lower()
            assert ("cache-control:" in headers) == bool(cache)
            if cache:
                assert f"cache-control: {cache}" in headers
        assert "404 Not Found" in request(f"docs.{domain}", "/missing").stderr
        assert "404 Not Found" in request("unknown.example.invalid", "/").stderr
    finally:
        _docker(*command, "down", check=False)
        _docker("volume", "rm", project, check=False)
        _docker("network", "rm", project, check=False)
