# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Render the Traefik static config, file routes, and Compose inputs."""

import argparse
import ipaddress
import json
from pathlib import Path

# Each router's DNS label, path prefix, and service URL.
ROUTERS = {
    "web": ("factory", "", "http://web:3000"),
    "frontend": ("factory", "/bff/web/v1/", "http://frontend:8080"),
    "api": ("factory", "/api", "http://api:8000"),
    "events": ("factory", "/events", "http://events:8000"),
    "auth": ("factory", "/auth", "http://auth:8000"),
    "temporal-ui": ("temporal", "", "http://temporal-ui:8080"),
}


def listen_address(value: str) -> str:
    """Accept one literal IPv4 address and refuse the wildcard."""
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"listen address {value!r} is not a literal IPv4 address"
        ) from None
    if address.is_unspecified:
        raise argparse.ArgumentTypeError(
            "listen address must be one host address, not 0.0.0.0"
        )
    return str(address)


def static_config(domain: str, cert_mode: str) -> dict[str, object]:
    """The static config: one TLS entrypoint, a DNS resolver, file routes."""
    entry: dict[str, object] = {"address": ":8443"}
    if cert_mode == "wildcard":
        entry["http"] = {
            "tls": {
                "certResolver": "dns",
                "domains": [{"main": domain, "sans": [f"*.{domain}"]}],
            }
        }
    return {
        "entryPoints": {"websecure": entry},
        "certificatesResolvers": {
            "dns": {
                "acme": {
                    "storage": "/acme/acme.json",
                    "dnsChallenge": {"provider": "cloudflare"},
                }
            }
        },
        "providers": {"file": {"filename": "/etc/traefik/routes.yaml", "watch": False}},
    }


def routes(domain: str, cert_mode: str) -> dict[str, object]:
    """The file routes of one environment."""
    routers: dict[str, object] = {}
    services: dict[str, object] = {}
    for name, (label, prefix, url) in ROUTERS.items():
        host = f"{label}.{domain}"
        tls: dict[str, object] = {}
        if cert_mode == "per-name":
            tls = {"certResolver": "dns", "domains": [{"main": host}]}
        routers[name] = {
            "rule": f"Host(`{host}`)"
            + (f" && PathPrefix(`{prefix}`)" if prefix else ""),
            "entryPoints": ["websecure"],
            "service": name,
            "tls": tls,
            # A path rule outranks the web catch-all on the same host.
            "priority": 10 if prefix else 1,
        }
        services[name] = {"loadBalancer": {"servers": [{"url": url}]}}
    return {"http": {"routers": routers, "services": services}}


def main() -> None:
    """Write the three files into the output directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen-addr", type=listen_address, required=True)
    parser.add_argument(
        "--domain",
        required=True,
        help="DNS suffix shared by both UI names (tbhb.cloud for production)",
    )
    parser.add_argument("--cert-mode", choices=["per-name", "wildcard"], required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    # JSON is YAML, and Traefik reads these files as YAML.
    for name, document in (
        ("traefik.yaml", static_config(args.domain, args.cert_mode)),
        ("routes.yaml", routes(args.domain, args.cert_mode)),
    ):
        (args.out / name).write_text(json.dumps(document, indent=2) + "\n")
    (args.out / "compose.env").write_text(f"TRAEFIK_LISTEN_ADDR={args.listen_addr}\n")


if __name__ == "__main__":
    main()
