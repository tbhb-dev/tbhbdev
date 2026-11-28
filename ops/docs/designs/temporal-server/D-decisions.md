---
type: Design Appendix
title: Self-hosted Temporal server decisions
description: The open and decided questions of the self-hosted Temporal server design.
tags: [temporal, decisions, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Temporal server decisions

Back to [the design](README.md).

## Open

None.

## Decided

### D14. Does the server connect through PgBouncer?

- **Decided:** 2026-11-24, by ops.
- **Rule:** no. Temporal connects straight to its own Postgres. PgBouncer serves the shared Postgres instance alone, and this design doesn't run a PgBouncer exporter.
- **Why:** the connection pools of Temporal have fixed maximums in its persistence config. The server never opens more connections than the instance allows.
- **Undo:** two-way door. Put a pooling proxy in front later and point `POSTGRES_SEEDS` at it.
- **Record:** the pull request that adds this decision.

### D13. How much memory does each container get?

- **Decided:** 2026-11-24, by ops.
- **Rule:** the Postgres container gets 4G. Within it, Postgres uses 1G of shared buffers and allows 200 connections. The server gets 2G, and Alloy gets 512M. The UI, the proxy, and the sidecar get 256M each. The exporter gets 128M, and the one-shot jobs get 256M. Nobody has measured these, and plan step 8 checks peak use against them.
- **Why:** limits keep Temporal from starving the shared Postgres instance on the same host.
- **Undo:** two-way door. Change a limit in a reviewed pull request.
- **Record:** the pull request that adds this decision.

### D12. Which versions run, and how are they pinned?

- **Decided:** 2026-11-24, by ops.
- **Rule:** the Temporal server and `admin-tools` images at 1.32.2, Postgres 16, the Postgres exporter at v0.21.1, the UI at its newest release at build, and nginx and Alloy at the versions the observability stack pins. Every image pins its digest at build. Renovate proposes bumps, and ops merges the server and `admin-tools` bumps together.
- **Undo:** two-way door, inside the upgrade rules of D5.
- **Record:** the pull request that adds this decision.

### D11. How do operators observe Temporal?

- **Decided:** 2026-11-24, by ops.
- **Rule:** an Alloy container in the project, with no scrape port outside it.
  - **Metrics:** server-side metrics of Temporal, the Postgres exporter, container metrics through `cAdvisor`, and the host's file system metrics for the Temporal volume go to Mimir over the OpenTelemetry Protocol (OTLP).
  - **Logs:** the log files of Postgres in `jsonlog` format on the mounted log volume and the standard output of Temporal both go to Loki through Alloy.
  - **Traces:** the server exports OpenTelemetry spans over OTLP to Tempo, through its `OTEL_` environment variables.
  - **Dashboard:** one Grafana dashboard, built live and then backported into the dashboard files of the observability stack as the capacity dashboards were.
  - **Alerts:** alert-routing through the existing notification policy covers instance down, volume fill, backup failure, connection saturation, persistence latency, and task backlog.
  - **Health:** health checks in Compose on every long-running container, which the health gate of the deploy reads as the gate of the observability role does.
- **Why:** it matches the shared Postgres design and keeps the scrape inside the project network.
- **Undo:** two-way door. Remove the Alloy container and the dashboard.
- **Record:** the pull request that adds this decision.

### D10. Where do the credentials live?

- **Decided:** 2026-11-24. Ops decided on the vault and its items. The coordinating role sets the grant for the Connect token under the operator's standing authorization of 2026-11-12, in its own decision entry.
- **Rule:** a new vault stores the Postgres passwords and the object store key. It also stores the backup passphrase. The deploy resolves secret references into files mode 0600, and git stores only the references. Certificates come from the internal CA, never from 1Password.
- **Undo:** two-way door. Revoke the token's grant and drop the vault.
- **Record:** the pull request that adds this decision.

### D9. Where does the Temporal database live?

- **Decided:** 2026-11-24, by ops.
- **Rule:** a second Postgres instance on its own ext4 logical volume in the volume group of the data host, beside the volume of the shared Postgres instance. Free space stays unallocated for growth and snapshots. The deployment-specifics document states sizes and paths.
- **Why:** a full shared Postgres volume, an upgrade or crash of the shared Postgres instance leaves Temporal running.
- **Undo:** two-way door until data grows. Dump the databases and restore them elsewhere.
- **Record:** the pull request that adds this decision.

### D8. How are the databases backed up?

- **Decided:** 2026-11-24, by ops.
- **Rule:** a nightly encrypted `pg_dump` in custom format of both databases plus the roles goes to the bucket for Temporal in the object store, which keeps 7 daily copies and 4 weekly copies. A snapshot of the Temporal volume precedes every upgrade and goes away within 24 hours. A restore drill follows the first backup and every minor upgrade.
- **Why:** a dump restores into a fresh instance anywhere, and the object store runs on another host.
- **Undo:** two-way door. Stop the timer and delete the bucket.
- **Record:** the pull request that adds this decision.

### D7. Which namespaces exist, and who creates them?

- **Decided:** 2026-11-24, by ops.
- **Rule:** ops creates `workflows` with 14 days of retention and `sandbox` with 1 day, through a one-shot job that skips a namespace that already exists. Archival stays off.
- **Undo:** two-way door. Change the retention, or delete a namespace.
- **Record:** the pull request that adds this decision.

### D6. How does the Web UI serve the operator?

- **Decided:** 2026-11-24, by ops.
- **Rule:** the UI answers at `<ui-domain>` and at the tailnet label `<ui-service-name>`. Both go through an nginx HTTPS proxy in the project and the UI Tailscale Service, the same pattern as Grafana. The DNS record goes through the usual DNS path. Write actions stay off, and the UI connects to the frontend with its own client certificate.
- **Why:** one pattern for every web UI, and a read-only UI behind a narrow grant leaves workflow changes to clients with certificates.
- **Undo:** two-way door. Remove the record and the service.
- **Record:** the pull request that adds this decision.

### D5. How do schema setup and upgrades run?

- **Decided:** 2026-11-24, by ops.
- **Rule:** the `init` profile runs `temporal-sql-tool create` and `setup-schema` once. Every deploy runs `update-schema` on both databases, and the server starts only after it exits with success. Upgrades move one minor version at a time, schema first.
- **Undo:** two-way door for the process. A schema change goes forward only, and the pre-upgrade snapshot of D8 is the way back.
- **Record:** the pull request that adds this decision.

### D4. Does Temporal run as one process or as separate services?

- **Decided:** 2026-11-24, by ops.
- **Rule:** one container runs all four services in one process.
- **Why:** the expected load of a small number of workflows an hour, an estimate nobody has measured, doesn't need a split.
- **Undo:** two-way door. Start one container per service with `TEMPORAL_SERVICES`, against the same database.
- **Record:** the pull request that adds this decision.

### D3. What history shard count does the Temporal database get?

- **Decided:** 2026-11-24, by the operator, through the coordination pane.
- **Rule:** 128 history shards, as recommended.
- **Why:** the first database write by Temporal fixes the shard count. The template's default of 4 suits a test server, and 128 leaves headroom for one small process.
- **Undo:** one-way door. A new count needs a new database and a drain of the old cluster's workflows.
- **Record:** the pull request that adds this decision.

### D2. Is mutual transport layer security the only access control on the frontend?

- **Decided:** 2026-11-24, by the operator, through the coordination pane.
- **Rule:** yes, as recommended, for now. The frontend accepts only client certificates from the internal certificate authority (CA) and runs without an `authorizer`. The CA gains the server name of Temporal and client issuance for the gateway, the workers, the UI, and the server itself.
- **Why:** the claim mapper built into Temporal accepts JSON Web Tokens (JWT) from a key set, and nothing here issues them. Any client with a valid certificate gets full rights in every namespace, and the tailnet grant of D1 narrows who reaches the port.
- **Undo:** two-way door. Adding an `authorizer` later changes server configuration only, and clients keep their certificates.
- **Record:** the pull request that adds this decision.

### D1. May ops add a tailnet tag, two Tailscale Services, and their grants for Temporal?

- **Decided:** 2026-11-24, by the operator, through the coordination pane.
- **Rule:** yes, as recommended. The tailnet policy on main already defines the frontend service on TCP 7233 and the UI service on TCP 443, with grants and tests for the operator and the operator's devices. This adds one new tag for the Temporal sidecar, approved as the host of both services, and grants with policy tests: the host of the event gateway and the agent hosts connect to the frontend, and the data host connects to the object store for backups.
- **Why:** as for the CA and the 1Password Connect apps, the sidecar is the only way in. A new tag or grant needs the operator's decision before the policy change merges.
- **Undo:** two-way door. Revert the policy pull request, and the next apply removes the grants.
- **Record:** the pull request that adds this decision.
