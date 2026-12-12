---
type: Decision Record
title: Keep the Postgres container runtime
description: Keep Compose service names resolvable on the data host.
tags: [docker, postgres]
status: stable
decided: "2026-12-12"
---

# Keep `runc` for the Postgres stack

## Context

The data host defaults to `runsc`. PgBouncer and the exporters connect to other containers by Docker service name. The Postgres proof also connects to `pgbouncer` and `pg-exporter` from the database container. Compose places them on a project-scoped bridge network.

## Decision

Keep `runtime: runc` on every service in the Postgres Compose project, including the optional Tailscale sidecar.

## Options considered

The trials used isolated rootless Docker Engine 29.9.0 and `runsc` release 20261207.4 with `--ignore-cgroups`.

- With a per-service `dns:` list, Docker kept `127.0.0.11` in the container's resolver configuration and set the supplied address as a forwarding server. A direct query from `runsc` to that DNS server resolved the fixture's `postgres` name. The default lookup through `127.0.0.11` failed with `Connection refused`.
- A new user-defined bridge also used `127.0.0.11`. The lookup failed with `runsc` and resolved the `postgres` alias with `runc` on that network.

## Consequences

The stack uses the host kernel directly.

In the isolated Compose deployment, `docker inspect` confirmed `runc` for all four running services. The proof read `pg_up 1` and found all five client databases. Each PgBouncer login passed. [Postgres proof](../../ops/ansible/playbooks/postgres-proof.yml)

The optional Tailscale login remains unverified. Revisit the runtime when an isolated stack resolves its service names with `runsc`. Before switching the data host, inspect the runtime of every service and repeat the proof.
