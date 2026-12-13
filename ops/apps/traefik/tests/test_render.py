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
COMPOSE_TEMPLATE = APP / "compose.yaml.tmpl"
ADDRESS = "100.64.0.7"
# The two environments, each with a public domain and an internal one:
# production gets one certificate per public name, and dqt one public wildcard.
ENVIRONMENTS = {
    "prd": ("tbhb.dev", "tbhb.cloud", "per-name"),
    "dqt": ("dqt.tbhb.dev", "dqt.tbhb.cloud", "wildcard"),
}
# The Cloudflare zones the Traefik DNS token item must cover.
TOKEN_ZONES = ["tbhb.dev", "tbhb.cloud"]


def _render(
    tmp_path: Path, listen: str, domain: str, internal: str, certs: str, *extra: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # nosec B603: fixed script, test inputs
        [
            sys.executable,
            str(RENDER),
            "--listen-addr",
            listen,
            "--domain",
            domain,
            "--internal-domain",
            internal,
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
    domain, internal, certs = ENVIRONMENTS[environment]
    result = _render(tmp_path, ADDRESS, domain, internal, certs)
    assert result.returncode == 0, result.stderr
    return json.loads((tmp_path / "routes.yaml").read_text())["http"]


def _interpolate(text: str, env: dict[str, str]) -> str:
    env = {"REGISTRY_CACHE_HOST": "registry.example.invalid", **env}

    def value(match: re.Match[str]) -> str:
        name, operator, rest = match["name"], match["op"], match["rest"]
        if name in env:
            return env[name]
        assert operator == ":-", f"{name} is required: {rest}"
        return rest

    return re.sub(r"\$\{(?P<name>\w+)(?:(?P<op>:[-?])(?P<rest>[^}]*))?\}", value, text)


def _compose(tmp_path: Path, environment: str) -> dict[str, Any]:
    domain, internal, certs = ENVIRONMENTS[environment]
    assert _render(tmp_path, ADDRESS, domain, internal, certs).returncode == 0
    return yaml.safe_load(_interpolate((tmp_path / "compose.yaml").read_text(), {}))


@pytest.mark.parametrize("listen", ["0.0.0.0", "::", "tailnet", "100.64.0.7/32"])
def test_the_listener_refuses_anything_but_one_literal_address(
    tmp_path: Path, listen: str
) -> None:
    result = _render(tmp_path, listen, "dqt.tbhb.dev", "dqt.tbhb.cloud", "wildcard")
    assert result.returncode != 0
    assert "listen" in result.stderr
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_routes_send_each_name_and_path_to_its_service(
    tmp_path: Path, environment: str
) -> None:
    domain, internal, _ = ENVIRONMENTS[environment]
    http = _routes(tmp_path, environment)
    rules = {name: router["rule"] for name, router in http["routers"].items()}
    factory = f"Host(`factory.{internal}`)"
    assert rules == {
        "web": factory,
        "bff": (
            f"{factory} && (PathPrefix(`/api/v1/`) || Path(`/api/v1`)"
            " || PathPrefix(`/auth/`))"
        ),
        "bff-ios": f"{factory} && (PathPrefix(`/bff/ios/`) || Path(`/bff/ios`))",
        "bff-macos": f"{factory} && (PathPrefix(`/bff/macos/`) || Path(`/bff/macos`))",
        "events": f"Host(`{domain}`) && PathPrefix(`/events`)",
        "factory-api": f"Host(`factory-api.{internal}`)",
        "temporal-ui": f"Host(`temporal.{internal}`)",
    }
    urls = {
        name: service["loadBalancer"]["servers"][0]["url"]
        for name, service in http["services"].items()
    }
    assert urls == {
        "web": "http://caddy:8080",
        "bff": "http://bff-web:8080",
        "bff-ios": "http://bff-ios:8080",
        "bff-macos": "http://bff-macos:8080",
        "events": "http://events:8000",
        "factory-api": "http://api:8080",
        "temporal-ui": "http://temporal-ui:8080",
    }
    for name, router in http["routers"].items():
        assert router["service"] == name
        assert router["entryPoints"] == ["websecure"]
    # The BFF paths are nested inside the catch-all, so they must win.
    routers = http["routers"]
    assert routers["bff"]["priority"] == 10
    assert routers["bff-macos"]["priority"] == 10
    assert routers["web"]["priority"] == 1


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_certificates_follow_the_cert_mode(tmp_path: Path, environment: str) -> None:
    domain, internal, certs = ENVIRONMENTS[environment]
    http = _routes(tmp_path, environment)
    static = json.loads((tmp_path / "traefik.yaml").read_text())
    entry = static["entryPoints"]["websecure"]
    assert entry["address"] == ":8443"
    acme = static["certificatesResolvers"]["dns"]["acme"]
    assert acme["dnsChallenge"]["provider"] == "cloudflare"
    # The internal names resolve in private DNS only, so the challenge check
    # asks public resolvers.
    assert acme["dnsChallenge"]["resolvers"] == ["1.1.1.1:53", "8.8.8.8:53"]
    tls = {name: r["tls"] for name, r in http["routers"].items()}
    # One router asks for the internal wildcard; the rest reuse it.
    wildcard = {"certResolver": "dns", "domains": [{"main": f"*.{internal}"}]}
    assert [name for name, t in tls.items() if t == wildcard] == ["web"]
    assert "tls" not in entry.get("http", {})
    # The public router owns its certificate.
    domains = (
        [{"main": domain, "sans": [f"*.{domain}"]}]
        if certs == "wildcard"
        else [{"main": domain}]
    )
    assert tls["events"] == {"certResolver": "dns", "domains": domains}
    assert all(t == {} for n, t in tls.items() if n not in {"web", "events"})


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_a_second_render_is_byte_identical(tmp_path: Path, environment: str) -> None:
    # The play compares checksums of the rendered files, so equal output means
    # a second run reports changed=0.
    _routes(tmp_path / "first", environment)
    _routes(tmp_path / "second", environment)
    for name in ("compose.yaml", "routes.yaml", "traefik.yaml", "compose.env"):
        assert (tmp_path / "first" / name).read_bytes() == (
            tmp_path / "second" / name
        ).read_bytes()


def test_the_ca_server_flag_points_the_resolver_at_a_private_ca(
    tmp_path: Path,
) -> None:
    ca = "https://ca.example.invalid/acme/acme/directory"
    result = _render(
        tmp_path,
        ADDRESS,
        "dqt.tbhb.dev",
        "dqt.tbhb.cloud",
        "wildcard",
        "--ca-server",
        ca,
    )
    assert result.returncode == 0, result.stderr
    static = json.loads((tmp_path / "traefik.yaml").read_text())
    assert static["certificatesResolvers"]["dns"]["acme"]["caServer"] == ca


def test_without_a_ca_server_the_resolver_keeps_the_default_ca(
    tmp_path: Path,
) -> None:
    _routes(tmp_path, "dqt")
    static = json.loads((tmp_path / "traefik.yaml").read_text())
    assert "caServer" not in static["certificatesResolvers"]["dns"]["acme"]


def test_the_temporal_host_flag_names_the_temporal_route(tmp_path: Path) -> None:
    host = "workflows.dqt.tbhb.cloud"
    result = _render(
        tmp_path,
        ADDRESS,
        "dqt.tbhb.dev",
        "dqt.tbhb.cloud",
        "wildcard",
        "--temporal-host",
        host,
    )
    assert result.returncode == 0, result.stderr
    routers = json.loads((tmp_path / "routes.yaml").read_text())["http"]["routers"]
    assert routers["temporal-ui"]["rule"] == f"Host(`{host}`)"
    assert routers["web"]["rule"] == "Host(`factory.dqt.tbhb.cloud`)"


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
    assert "api" in service["networks"]
    assert compose["networks"]["api"] == {"name": "api_default", "external": True}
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
    assert set(compose["secrets"][secret["source"]]) == {"file", "x-zones"}


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_the_dns_token_item_covers_the_public_and_internal_zones(
    tmp_path: Path, environment: str
) -> None:
    compose = _compose(tmp_path, environment)
    assert compose["secrets"]["dns-token"]["x-zones"] == TOKEN_ZONES
    domain, internal, _ = ENVIRONMENTS[environment]
    for name in (domain, internal):
        assert any(name == zone or name.endswith(f".{zone}") for zone in TOKEN_ZONES)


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
    assert re.fullmatch(
        r"traefik:[^@]+@sha256:[0-9a-f]{64}",
        service["image"].split("/cache/dockerhub/library/", 1)[1],
    )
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


def test_the_limit_flags_set_the_memory_limit_and_oom_score_adj(
    tmp_path: Path,
) -> None:
    result = _render(
        tmp_path,
        ADDRESS,
        "dqt.tbhb.dev",
        "dqt.tbhb.cloud",
        "wildcard",
        "--mem-limit",
        "128m",
        "--oom-score-adj",
        "500",
    )
    assert result.returncode == 0, result.stderr
    rendered = (tmp_path / "compose.yaml").read_text()
    assert "{{" not in rendered
    service = yaml.safe_load(_interpolate(rendered, {}))["services"]["traefik"]
    assert service["mem_limit"] == "128m"
    assert str(service["oom_score_adj"]) == "500"


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_without_limit_flags_the_compose_defaults_stand(
    tmp_path: Path, environment: str
) -> None:
    service = _compose(tmp_path, environment)["services"]["traefik"]
    assert "TRAEFIK_MEM_LIMIT" not in (tmp_path / "compose.env").read_text()
    assert service["mem_limit"] == "256m"
    assert str(service["oom_score_adj"]) == "0"


def test_compose_is_rendered_from_checked_template(tmp_path: Path) -> None:
    assert COMPOSE_TEMPLATE.is_file()
    _routes(tmp_path, "dqt")
    rendered = (tmp_path / "compose.yaml").read_text()
    assert "{{" not in rendered
    assert ADDRESS in rendered


@pytest.mark.parametrize(
    "flag, value", [("--mem-limit", "lots"), ("--oom-score-adj", "1001")]
)
def test_a_malformed_limit_is_refused(tmp_path: Path, flag: str, value: str) -> None:
    result = _render(
        tmp_path, ADDRESS, "dqt.tbhb.dev", "dqt.tbhb.cloud", "wildcard", flag, value
    )
    assert result.returncode != 0
    assert flag in result.stderr
    assert list(tmp_path.iterdir()) == []
