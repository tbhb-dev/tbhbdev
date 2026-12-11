# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

APP = Path(__file__).parents[1]
RENDER = APP / "render.py"
COMPOSE = APP / "compose.yaml"
ADDRESS = "100.64.0.7"
# The two environments: production gets one certificate per name, and the
# dev, QA, and test environment gets one wildcard.
ENVIRONMENTS = {
    "production": ("app.example.invalid", "per-name"),
    "dev": ("dev.example.invalid", "wildcard"),
}


def _render(
    tmp_path: Path, listen: str, domain: str, certs: str, *extra: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # nosec B603: fixed script, test inputs
        [
            sys.executable,
            str(RENDER),
            "--listen-addr",
            listen,
            "--domain",
            domain,
            "--cert-mode",
            certs,
            "--out",
            str(tmp_path),
            *extra,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def _routes(tmp_path: Path, environment: str) -> dict[str, Any]:
    domain, certs = ENVIRONMENTS[environment]
    result = _render(tmp_path, ADDRESS, domain, certs)
    assert result.returncode == 0, result.stderr
    return json.loads((tmp_path / "routes.yaml").read_text())["http"]


def _interpolate(text: str, env: dict[str, str]) -> str:
    def value(match: re.Match[str]) -> str:
        name, operator, rest = match["name"], match["op"], match["rest"]
        if name in env:
            return env[name]
        assert operator == ":-", f"{name} is required: {rest}"
        return rest

    return re.sub(r"\$\{(?P<name>\w+)(?:(?P<op>:[-?])(?P<rest>[^}]*))?\}", value, text)


def _compose(tmp_path: Path, environment: str) -> dict[str, Any]:
    domain, certs = ENVIRONMENTS[environment]
    assert _render(tmp_path, ADDRESS, domain, certs).returncode == 0
    env = dict(
        line.split("=", 1) for line in (tmp_path / "compose.env").read_text().split()
    )
    return yaml.safe_load(_interpolate(COMPOSE.read_text(), env))


@pytest.mark.parametrize("listen", ["0.0.0.0", "::", "tailnet", "100.64.0.7/32"])
def test_the_listener_refuses_anything_but_one_literal_address(
    tmp_path: Path, listen: str
) -> None:
    result = _render(tmp_path, listen, "dev.example.invalid", "wildcard")
    assert result.returncode != 0
    assert "listen" in result.stderr
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_routes_send_each_name_and_path_to_its_service(
    tmp_path: Path, environment: str
) -> None:
    domain = ENVIRONMENTS[environment][0]
    http = _routes(tmp_path, environment)
    rules = {name: router["rule"] for name, router in http["routers"].items()}
    assert rules == {
        "web": f"Host(`{domain}`)",
        "frontend": f"Host(`{domain}`) && PathPrefix(`/api/v1/`)",
        "api": f"Host(`{domain}`) && PathPrefix(`/api`)",
        "events": f"Host(`{domain}`) && PathPrefix(`/events`)",
        "auth": f"Host(`{domain}`) && PathPrefix(`/auth`)",
        "temporal-ui": f"Host(`temporal.{domain}`)",
    }
    urls = {
        name: service["loadBalancer"]["servers"][0]["url"]
        for name, service in http["services"].items()
    }
    assert urls == {
        "web": "http://caddy:8080",
        "frontend": "http://frontend:8080",
        "api": "http://api:8000",
        "events": "http://events:8000",
        "auth": "http://auth:8000",
        "temporal-ui": "http://temporal-ui:8080",
    }
    for name, router in http["routers"].items():
        assert router["service"] == name
        assert router["entryPoints"] == ["websecure"]
    # The web API prefix is nested inside the general API prefix.
    routers = http["routers"]
    assert (
        routers["frontend"]["priority"]
        > routers["api"]["priority"]
        > routers["web"]["priority"]
    )


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_certificates_follow_the_cert_mode(tmp_path: Path, environment: str) -> None:
    domain, certs = ENVIRONMENTS[environment]
    http = _routes(tmp_path, environment)
    static = json.loads((tmp_path / "traefik.yaml").read_text())
    entry = static["entryPoints"]["websecure"]
    assert entry["address"] == ":8443"
    assert (
        static["certificatesResolvers"]["dns"]["acme"]["dnsChallenge"]["provider"]
        == "cloudflare"
    )
    tls = {name: r["tls"] for name, r in http["routers"].items()}
    assert "tls" not in entry.get("http", {})
    if certs == "wildcard":
        # Each router names the wildcard, so the route owns its certificate.
        wildcard = {
            "certResolver": "dns",
            "domains": [{"main": domain, "sans": [f"*.{domain}"]}],
        }
        assert all(t == wildcard for t in tls.values())
    else:
        for name in ("web", "temporal-ui"):
            host = domain if name == "web" else f"temporal.{domain}"
            assert tls[name] == {"certResolver": "dns", "domains": [{"main": host}]}


def test_the_ca_server_flag_points_the_resolver_at_a_private_ca(
    tmp_path: Path,
) -> None:
    ca = "https://ca.example.invalid/acme/acme/directory"
    result = _render(
        tmp_path, ADDRESS, "dev.example.invalid", "wildcard", "--ca-server", ca
    )
    assert result.returncode == 0, result.stderr
    static = json.loads((tmp_path / "traefik.yaml").read_text())
    assert static["certificatesResolvers"]["dns"]["acme"]["caServer"] == ca


def test_without_a_ca_server_the_resolver_keeps_the_default_ca(
    tmp_path: Path,
) -> None:
    _routes(tmp_path, "dev")
    static = json.loads((tmp_path / "traefik.yaml").read_text())
    assert "caServer" not in static["certificatesResolvers"]["dns"]["acme"]


def test_the_temporal_host_flag_names_the_temporal_route(tmp_path: Path) -> None:
    host = "workflows.dev.example.invalid"
    result = _render(
        tmp_path,
        ADDRESS,
        "dev.example.invalid",
        "wildcard",
        "--temporal-host",
        host,
    )
    assert result.returncode == 0, result.stderr
    routers = json.loads((tmp_path / "routes.yaml").read_text())["http"]["routers"]
    assert routers["temporal-ui"]["rule"] == f"Host(`{host}`)"
    assert routers["web"]["rule"] == "Host(`dev.example.invalid`)"


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_the_static_config_reads_routes_from_a_file_only(
    tmp_path: Path, environment: str
) -> None:
    _routes(tmp_path, environment)
    static = json.loads((tmp_path / "traefik.yaml").read_text())
    assert static["providers"] == {
        "file": {"filename": "/etc/traefik/routes.yaml", "watch": False}
    }


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_compose_binds_one_address_and_mounts_no_docker_socket(
    tmp_path: Path, environment: str
) -> None:
    compose = _compose(tmp_path, environment)
    service = compose["services"]["traefik"]
    assert service["ports"] == [f"{ADDRESS}:443:8443/tcp"]
    assert "web-ingress" in service["networks"]
    assert compose["networks"]["web-ingress"]["external"] is True
    assert "docker.sock" not in json.dumps(compose)
    for volume in service["volumes"]:
        assert "/var/run" not in str(volume)
        assert "/run/docker" not in str(volume)


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_the_dns_token_comes_from_a_0400_file_secret(
    tmp_path: Path, environment: str
) -> None:
    compose = _compose(tmp_path, environment)
    service = compose["services"]["traefik"]
    (secret,) = service["secrets"]
    assert secret["mode"] == 0o400
    assert secret["uid"] == service["user"].split(":")[0]
    assert service["environment"]["CF_DNS_API_TOKEN_FILE"] == (
        f"/run/secrets/{secret['target']}"
    )
    assert list(compose["secrets"]) == [secret["source"]]
    assert set(compose["secrets"][secret["source"]]) == {"file"}


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_the_service_is_limited_and_hardened(tmp_path: Path, environment: str) -> None:
    compose = _compose(tmp_path, environment)
    service = compose["services"]["traefik"]
    assert service["mem_limit"]
    assert service["cpus"]
    assert service["pids_limit"] == 128
    assert service["runtime"] == "runc"
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert "cap_add" not in service
    assert "no-new-privileges:true" in service["security_opt"]
    assert re.fullmatch(r"traefik:[^@]+@sha256:[0-9a-f]{64}", service["image"])
    assert service["volumes"][0].endswith(":/etc/traefik:ro")


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_the_acme_volume_is_owned_by_the_traefik_user_before_start(
    tmp_path: Path, environment: str
) -> None:
    compose = _compose(tmp_path, environment)
    service = compose["services"]["traefik"]
    init = compose["services"]["acme-permissions"]
    uid, gid = service["user"].split(":")
    assert service["depends_on"]["acme-permissions"] == {
        "condition": "service_completed_successfully"
    }
    assert "acme:/acme" in service["volumes"]
    assert "acme:/acme" in init["volumes"]
    assert f"chown -R {uid}:{gid} /acme" in init["command"][0]
    assert init["restart"] == "no"
    assert init["network_mode"] == "none"
    assert init["cap_drop"] == ["ALL"]


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_traefik_trusts_the_root_installed_beside_its_config(
    tmp_path: Path, environment: str
) -> None:
    service = _compose(tmp_path, environment)["services"]["traefik"]
    # The config directory mounts at /etc/traefik, where the play installs the root.
    assert service["environment"]["LEGO_CA_CERTIFICATES"] == "/etc/traefik/root_ca.crt"
