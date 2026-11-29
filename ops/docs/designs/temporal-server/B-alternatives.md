---
type: Design Appendix
title: Self-hosted Temporal server alternatives
description: The options the Temporal server design didn't take, and why.
tags: [temporal, alternatives, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Temporal server alternatives

Back to [the design](README.md).

| Option | Why not |
| --- | --- |
| `Temporal Cloud` | A paid service, which the operator ruled out |
| The `temporalio/auto-setup` image | Docker Hub marks it unmaintained, and it doesn't get updates |
| The development server of Temporal, `temporal server start-dev` | It targets local development, not a long-lived service |
| Separate frontend, history, matching, and worker containers | It adds four containers and their membership ports for a load one process serves. The same database supports a split later |
| A second Postgres instance for Temporal on its own volume | The first draft chose it (D9) so that an upgrade, crash, or full volume of the shared instance would leave Temporal running. tbhb reversed it on 2026-11-29: a second instance doubles the backups, the monitoring, and the upgrades to run. The shared instance now hosts both databases and takes on the shared failure domain and one connection limit |
| Postgres 17, 18, or 19 for the shared instance | The Temporal documentation lists Postgres up to 16 as tested. A newer major waits for Temporal to list it |
| Elasticsearch or OpenSearch for visibility | Postgres 12 and later serves advanced visibility, and a search cluster adds a service to run and back up |
| Base backups with write-ahead log archiving | Point-in-time recovery adds a write-ahead log archive to run and test. ops can add it later without changing the dumps |
| A snapshot of the shared volume before each Temporal upgrade | It covers the gateway data too, and it stays on the same disk. A dump of the two Temporal databases is smaller and restores anywhere |
| A published host port for the frontend, as the object store does | With the sidecar, Compose doesn't publish a port. Neither the host firewall nor the host's own tailnet node matters |
| The default JSON Web Token claim mapper | It needs a token issuer and a signing key that don't exist yet |
| One shared login through an identity provider for the Web UI | That shared login isn't available yet, and the read-only UI behind a narrow grant serves one operator |
| The host's own collector scraping the containers | It needs a fixed subnet and host access to container addresses. An Alloy container in the project matches the shared Postgres design |
| Temporal connecting through the PgBouncer of the shared instance | The connection pools of Temporal have fixed maximums. PgBouncer adds a hop for no gain, so Temporal connects straight to the Postgres port |
| A published host port bound to the tailnet address for the UI | The Tailscale Service and the proxy give the same names as Grafana with no host port |
