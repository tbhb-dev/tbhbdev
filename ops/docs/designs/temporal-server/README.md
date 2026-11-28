---
type: Design Draft
title: Self-hosted Temporal server
description: A Temporal server with its own Postgres instance on the data host, for the event gateway and the workflow workers.
tags: [temporal, postgres, deployment, design]
status: draft
owner: ops
updated: "2026-11-24"
decisions_open: 0
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Temporal server, self-hosted

| Status | Owner | Updated | Needs from tbhb |
| --- | --- | --- | --- |
| Draft | ops | 2026-11-24 | Nothing |

## Summary

The operator chose Temporal to run event-driven workflows behind the event gateway, self-hosted with no paid service. The Temporal target of the gateway needs a server. None runs yet.

One Temporal server process runs all four services on the data host, with its own Postgres 16 instance on its own logical volume. A Tailscale Service fronts the gRPC frontend. Every client presents a certificate from the internal certificate authority under mutual Transport Layer Security (TLS). Operators open the Web UI through the HTTPS proxy pattern that Grafana uses. An Alloy collector sends metrics, logs, and traces to the observability host.

Zero decisions remain open, because the operator answered D1 to D3. A separate deployment-specifics document, kept outside this repository, gives the value of each placeholder that the design uses.

## Decisions for tbhb

None.

## Already decided

The operator decided D1, D2, and D3, and ops decided D4 to D14, all on 2026-11-24. [Appendix D](D-decisions.md) gives each rule, reason, and way back.

- [D1](D-decisions.md#d1-may-ops-add-a-tailnet-tag-two-tailscale-services-and-their-grants-for-temporal): yes, one new tailnet tag serves the Temporal sidecar and comes with grants and policy tests.
- [D2](D-decisions.md#d2-is-mutual-transport-layer-security-the-only-access-control-on-the-frontend): yes, mutual TLS is the only access control on the frontend for now.
- [D3](D-decisions.md#d3-what-history-shard-count-does-the-temporal-database-get): 128 history shards.
- [D4](D-decisions.md#d4-does-temporal-run-as-one-process-or-as-separate-services): one process runs all four services.
- [D5](D-decisions.md#d5-how-do-schema-setup-and-upgrades-run): a schema job runs before the server on every deploy, and upgrades move one minor version at a time.
- [D6](D-decisions.md#d6-how-does-the-web-ui-serve-the-operator): the Web UI answers through an HTTPS proxy and a Tailscale Service, read-only.
- [D7](D-decisions.md#d7-which-namespaces-exist-and-who-creates-them): ops creates `workflows` with 14 days of retention and `sandbox` with 1 day.
- [D8](D-decisions.md#d8-how-are-the-databases-backed-up): a nightly encrypted `pg_dump` to the object store keeps 7 daily and 4 weekly copies.
- [D9](D-decisions.md#d9-where-does-the-temporal-database-live): a second Postgres instance on its own logical volume.
- [D10](D-decisions.md#d10-where-do-the-credentials-live): credentials live in a new vault, and git holds only references.
- [D11](D-decisions.md#d11-how-do-operators-observe-temporal): an Alloy container in the project collects metrics, logs, and traces.
- [D12](D-decisions.md#d12-which-versions-run-and-how-are-they-pinned): server 1.32.2, Postgres 16, and every image pinned by digest.
- [D13](D-decisions.md#d13-how-much-memory-does-each-container-get): a memory limit on each container.
- [D14](D-decisions.md#d14-does-the-server-connect-through-pgbouncer): no PgBouncer in front of the Postgres instance of Temporal.

## Proposal

The data host runs one Docker Compose project, `temporal`. ops reviews and merges its files. No container publishes a host port:

| Container | Image | Runs |
| --- | --- | --- |
| `postgres` | `postgres:16`, the newest 16 minor at build | The databases `temporal` and `temporal_visibility`, with JSON logs |
| `schema` | `temporalio/admin-tools`, same version as the server | `temporal-sql-tool update-schema` once per deploy, then exits |
| `temporal` | `temporalio/server:1.32.2` | `temporal-server start` with the frontend, history, matching, and worker services in one process |
| `ui` | `temporalio/ui`, the newest release at build | The Temporal Web UI, read-only |
| `ui-tls` | `nginxinc/nginx-unprivileged`, the nginx version the observability stack pins | The HTTPS proxy in front of the UI, as Grafana's `grafana-tls` |
| `postgres-exporter` | `prometheuscommunity/postgres-exporter:v0.21.1` | Postgres metrics |
| `alloy` | `grafana/alloy`, the version the observability stack pins | Scrapes metrics and collects logs, then sends them over OpenTelemetry Protocol (OTLP) |
| `ts` | `tailscale/tailscale`, the version the other apps pin | The sidecar that hosts the frontend and UI Tailscale Services |

Renovate proposes bumps, and every image pins its digest at build. The `init` profile creates the databases on the first deploy, and the `backup` profile runs the nightly dump, each as a one-shot job.

The roles:

- **ops** runs the host, the volume, the Compose project, the deploy, the backups, the dashboards, and the alert rules. From merged code, ops runs every deploy.
- **DNS maintainer** adds the `<ui-domain>` record through the usual DNS path.
- **Administrator role** sets up the Tailscale Services after the policy change merges.
- **Gateway maintainer** points the Temporal target of the gateway at this server with a client certificate (see the event gateway design).
- **tools** runs the workflow workers, which connect the same way.
- **Operator** answered D1, D2, and D3 on 2026-11-24.

## How it works

### Process and database instance

One process runs all four services. The expected load, a small number of workflows an hour, doesn't need a split ([D4](D-decisions.md#d4-does-temporal-run-as-one-process-or-as-separate-services)). Its own Postgres instance sits beside the shared Postgres instance on the data host, and a load, upgrade, or crash on one leaves the other running ([D9](D-decisions.md#d9-where-does-the-temporal-database-live)). This instance runs Postgres 16, the newest major that Temporal lists as tested ([appendix A](A-evidence.md#versions)).

On the data host, the second disk forms one volume group with one logical volume per Postgres instance. The volume group keeps free space for growth and snapshots. Sizes and paths come from the deployment-specifics document. A data directory one level below the mount point makes Postgres fail on an unmounted volume instead of starting empty.

A direct connection joins Temporal to its own Postgres, without PgBouncer ([D14](D-decisions.md#d14-does-the-server-connect-through-pgbouncer)).

### How clients connect

| Question | Answer |
| --- | --- |
| Who connects | The event gateway, the tools workers, the `temporal` command-line tool, and the Web UI |
| Network path | A Tailscale Service fronts the gRPC frontend on TCP 7233 and forwards raw TCP to the server. The UI connects to the frontend on the Compose network |
| Name | The frontend Tailscale Service's name |
| Transport security | Mutual TLS. Each client presents a leaf from the internal certificate authority (step-ca), and the server checks it ([D2](D-decisions.md#d2-is-mutual-transport-layer-security-the-only-access-control-on-the-frontend)) |
| Namespace authorization | None today. Any valid client certificate has full rights in every namespace, and the tailnet grant narrows who reaches the port ([D1](D-decisions.md#d1-may-ops-add-a-tailnet-tag-two-tailscale-services-and-their-grants-for-temporal)) |
| Discovery | Each client reads the frontend address and namespace from its own configuration. The `tbhbdev` configuration lists them for agents, and the issuance path of the CA delivers the certificate. 1Password never sends a secret to a client |
| Database | Postgres accepts connections from the server and the jobs, with Salted Challenge Response Authentication Mechanism (SCRAM) passwords from 1Password Connect |

### The web UI

The UI answers at `<ui-domain>` and at the tailnet label `<ui-service-name>`, as Grafana answers at `<grafana-domain>` and at its own tailnet name ([D6](D-decisions.md#d6-how-does-the-web-ui-serve-the-operator)). An `ui-tls` nginx container serves HTTPS on container port 8443 with a host-provided certificate, the pattern the observability stack's `grafana-tls` proxy uses. The UI Tailscale Service forwards TCP 443 to it, and the DNS record for `<ui-domain>` points at that service. The UI runs with write actions off.

### Namespaces and schema

ops creates `workflows` with 14 days of retention and `sandbox` with 1 day, through a one-shot job ([D7](D-decisions.md#d7-which-namespaces-exist-and-who-creates-them)). The first deploy runs the `init` profile once. Every later deploy runs `schema` first, and the server starts only after it exits with success. Upgrades move one minor version at a time ([D5](D-decisions.md#d5-how-do-schema-setup-and-upgrades-run)).

### Observability

An Alloy container in the project scrapes the metrics endpoint of Temporal, the Postgres exporter, and container metrics, reads Postgres `jsonlog` files from the mounted log volume and the container logs of Temporal, and sends everything over the existing OTLP path to Mimir and Loki. Traces from Temporal go to Tempo over OTLP. One Grafana dashboard covers the service, and alert rules route like the existing ones ([D11](D-decisions.md#d11-how-do-operators-observe-temporal)). [Appendix C](C-deployment.md#observability) lists the metrics, alerts, and health checks.

### Backups

A nightly `pg_dump` of both databases, encrypted, goes to a bucket of its own in the object store on another host. A snapshot of the Temporal volume precedes every upgrade ([D8](D-decisions.md#d8-how-are-the-databases-backed-up)).

## Risks and unknowns

| Risk or unknown | Effect if it goes wrong | What handles it | Evidence |
| --- | --- | --- | --- |
| The CA can't issue client certificates today | No client can connect under mutual TLS | Plan step 2 changes the CA before the deploy | Existing, the documentation of the CA |
| The client-auth setting covers internode traffic too | The built-in worker service fails to reach its own frontend | Give the server its own client certificate, or mount a full config file | Unverified until the deploy |
| Leaves from the CA expire after 72 hours by default | Clients and the server fail mutual TLS within days | A renewal timer on each host, and an alert at 24 hours left | Existing lifetime, unverified renewal path |
| Every client certificate has full rights | A leaked worker key can reset or stop any workflow | Short certificate lifetimes, the tailnet grant, and a later claim mapper | New |
| Both Postgres instances share one disk | A disk failure loses both databases | Nightly dumps leave the host | New |
| A snapshot fills the volume group's free space | The snapshot becomes invalid, and the volume of the shared Postgres instance can't grow | Snapshot size cap, removal within 24 hours, and a fill alert | New |

## Plan

| Step | What changes | Done when | Owner |
| --- | --- | --- | --- |
| 1 | A pull request to the tailnet policy that makes the new tag the host of the existing frontend and UI services. The same pull request adds the grants of [D1](D-decisions.md#d1-may-ops-add-a-tailnet-tag-two-tailscale-services-and-their-grants-for-temporal) and their policy tests | The policy tests accept each granted path and deny the rest | ops |
| 2 | CA change: the server name and client issuance for the gateway, workers, UI, and server | A test certificate for each client verifies against the internal root | ops |
| 3 | 1Password items in a new vault and the Connect token grant | The dry run of the deploy resolves the references | ops, with the grant from the coordinating role |
| 4 | Host change: the Temporal logical volume through the existing volume role, with ledger rows | The volume shows its size and ext4 at its mount | ops |
| 5 | `<app-directory>`, built by a Codex build run. The run writes the Compose file, the proxy and sidecar configuration, the Alloy configuration, the runtime settings file of the server, the backup job, the dashboard, and offline tests | The repository's gates pass and two reviews clear the exact head | ops |
| 6 | Tailscale Services for the frontend and the UI, after step 1 merges | Both services list the sidecar as their host | Administrator role |
| 7 | DNS record for `<ui-domain>` through the usual DNS path, with an internal DNS alias to the `svc:<ui-service-name>` service address | The name resolves on the tailnet to the UI service | DNS maintainer |
| 8 | Deploy from merged main: `init` once, then `up`, then the namespace job | The health gate passes, rerunning the schema job succeeds without changes, and `temporal operator cluster health` succeeds through the frontend service | ops |
| 9 | Certificate renewal timers, the backup timer, alert rules, and the first restore drill | The drill's scratch server lists the workflows of the restored dump | ops |
| 10 | The gateway's Temporal target connects | Step 11b of the plan for the event gateway passes against this server | Gateway maintainer |

### Later

These wait for a need, and nothing in today's deploy depends on them:

- A claim mapper that reads each certificate's identity and grants per-namespace roles, as a custom server build.
- UI write actions, and a central login for the UI.
- Archival to the object store.
- Separate service containers, if load grows.
- Write-ahead log archiving for point-in-time recovery.
- A copy of the dumps on the backup host, once the object store replicates.

## Appendices

- [A. Evidence](A-evidence.md): the sources for each claim, labeled proven, existing, new, or unverified.
- [B. Alternatives considered](B-alternatives.md): the options not taken, and why.
- [C. Deployment](C-deployment.md): the Compose sketch, ports, credentials, observability, and backups.
- [D. Decisions](D-decisions.md): 0 open, then the decided record.
