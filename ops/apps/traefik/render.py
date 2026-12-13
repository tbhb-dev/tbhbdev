# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Render the Traefik static config, file routes, and Compose inputs."""

import argparse
import ipaddress
import json
import re
from pathlib import Path

# Each router: its host (the public domain, `factory.<internal>`,
# `factory-api.<internal>`, or `temporal.<internal>`), path rule, service URL, and priority.
# The BFF paths take precedence over the catch-all web router, which Caddy serves.
ROUTERS = {
    "web": ("factory", "", "http://caddy:8080", 1),
    "bff": (
        "factory",
        "(PathPrefix(`/api/v1/`) || Path(`/api/v1`) || PathPrefix(`/auth/`))",
        "http://bff-web:8080",
        10,
    ),
    "bff-ios": (
        "factory",
        "(PathPrefix(`/bff/ios/`) || Path(`/bff/ios`))",
        "http://bff-ios:8080",
        10,
    ),
    "bff-macos": (
        "factory",
        "(PathPrefix(`/bff/macos/`) || Path(`/bff/macos`))",
        "http://bff-macos:8080",
        10,
    ),
    "events": ("public", "PathPrefix(`/events`)", "http://events:8000", 10),
    # The API answers on its own name, so its paths carry no prefix.
    "factory-api": ("factory-api", "", "http://api:8080", 1),
    "temporal-ui": ("temporal", "", "http://temporal-ui:8080", 1),
}
# The internal wildcard certificate is requested by this one router.
WILDCARD_ROUTER = "web"
# The internal names resolve in private DNS only, so the DNS-01 propagation
# check asks public resolvers.
PUBLIC_RESOLVERS = ["1.1.1.1:53", "8.8.8.8:53"]
COMPOSE_TEMPLATE = Path(__file__).with_name("compose.yaml.tmpl")
DEFAULT_MEM_LIMIT = "256m"
DEFAULT_OOM_SCORE_ADJ = 0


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


def mem_limit(value: str) -> str:
    """Accept a Compose memory size such as 128m."""
    if not re.fullmatch(r"[1-9][0-9]*[bkmg]", value):
        raise argparse.ArgumentTypeError(
            f"memory limit {value!r} is not a size such as 128m"
        )
    return value


def oom_score_adj(value: str) -> int:
    """Accept an OOM score adjustment from -1000 to 1000."""
    try:
        score = int(value)
    except ValueError:
        score = 1001
    if not -1000 <= score <= 1000:
        raise argparse.ArgumentTypeError(
            f"oom score adjustment {value!r} is not an integer from -1000 to 1000"
        )
    return score


def static_config(ca_server: str | None) -> dict[str, object]:
    """The static config: one TLS entrypoint, a DNS resolver, file routes."""
    acme: dict[str, object] = {
        "storage": "/acme/acme.json",
        "dnsChallenge": {
            "provider": "cloudflare",
            "resolvers": PUBLIC_RESOLVERS,
        },
    }
    if ca_server:
        acme["caServer"] = ca_server
    return {
        "entryPoints": {"websecure": {"address": ":8443"}},
        "certificatesResolvers": {"dns": {"acme": acme}},
        "providers": {"file": {"filename": "/etc/traefik/routes.yaml", "watch": False}},
    }


def routes(
    domain: str, internal: str, cert_mode: str, temporal_host: str
) -> dict[str, object]:
    """The file routes of one environment."""
    routers: dict[str, object] = {}
    services: dict[str, object] = {}
    for name, (kind, path_rule, url, priority) in ROUTERS.items():
        if kind == "temporal":
            host = temporal_host
        else:
            host = domain if kind == "public" else f"{kind}.{internal}"
        tls: dict[str, object] = {}
        if name == WILDCARD_ROUTER:
            tls = {"certResolver": "dns", "domains": [{"main": f"*.{internal}"}]}
        elif kind == "public":
            # A public router names its certificate, so the route owns it.
            domains = (
                [{"main": domain, "sans": [f"*.{domain}"]}]
                if cert_mode == "wildcard"
                else [{"main": host}]
            )
            tls = {"certResolver": "dns", "domains": domains}
        routers[name] = {
            "rule": f"Host(`{host}`)" + (f" && {path_rule}" if path_rule else ""),
            "entryPoints": ["websecure"],
            "service": name,
            "tls": tls,
            "priority": priority,
        }
        services[name] = {"loadBalancer": {"servers": [{"url": url}]}}
    return {"http": {"routers": routers, "services": services}}


def render_compose(
    listen_addr: str, mem_limit_value: str | None, oom_score_adj_value: int | None
) -> str:
    """Render compose.yaml from the checked template."""
    rendered = COMPOSE_TEMPLATE.read_text()
    replacements = {
        "{{TRAEFIK_LISTEN_ADDR}}": listen_addr,
        "{{TRAEFIK_MEM_LIMIT}}": mem_limit_value or DEFAULT_MEM_LIMIT,
        "{{TRAEFIK_OOM_SCORE_ADJ}}": str(
            DEFAULT_OOM_SCORE_ADJ
            if oom_score_adj_value is None
            else oom_score_adj_value
        ),
    }
    for placeholder, value in replacements.items():
        rendered = rendered.replace(placeholder, value)
    return rendered


def main() -> None:
    """Write the rendered files into the output directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen-addr", type=listen_address, required=True)
    parser.add_argument("--domain", required=True, help="the public domain")
    parser.add_argument("--internal-domain", required=True)
    parser.add_argument("--cert-mode", choices=["per-name", "wildcard"], required=True)
    parser.add_argument("--ca-server", help="ACME directory URL of a private CA")
    parser.add_argument(
        "--temporal-host",
        help="Temporal route name, default temporal.<internal-domain>",
    )
    parser.add_argument(
        "--mem-limit", type=mem_limit, help="memory limit, for example 128m"
    )
    parser.add_argument(
        "--oom-score-adj", type=oom_score_adj, help="OOM score adjustment"
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    # JSON is YAML, and Traefik reads these files as YAML.
    for name, document in (
        ("traefik.yaml", static_config(args.ca_server)),
        (
            "routes.yaml",
            routes(
                args.domain,
                args.internal_domain,
                args.cert_mode,
                args.temporal_host or f"temporal.{args.internal_domain}",
            ),
        ),
    ):
        (args.out / name).write_text(json.dumps(document, indent=2) + "\n")
    env = [f"TRAEFIK_LISTEN_ADDR={args.listen_addr}"]
    if args.mem_limit:
        env.append(f"TRAEFIK_MEM_LIMIT={args.mem_limit}")
    if args.oom_score_adj is not None:
        env.append(f"TRAEFIK_OOM_SCORE_ADJ={args.oom_score_adj}")
    (args.out / "compose.env").write_text("\n".join(env) + "\n")
    (args.out / "compose.yaml").write_text(
        render_compose(args.listen_addr, args.mem_limit, args.oom_score_adj)
    )


if __name__ == "__main__":
    main()
