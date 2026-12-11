---
type: Design Draft
title: Self-hosted Temporal server
description: A Temporal server with its databases in the shared Postgres instance on the data host, for the event gateway and the workflow workers.
tags: [temporal, postgres, deployment, design]
status: draft
owner: ops
updated: "2026-12-08"
decisions_open: 0
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Temporal server, self-hosted

| Status | Owner | Updated | Needs from tbhb |
| --- | --- | --- | --- |
| Draft | ops | 2026-12-08 | Nothing |

## Summary

The operator chose Temporal to run event-driven workflows behind the event gateway, self-hosted with no paid service. The Temporal target of the gateway needs a server. None runs yet.

One Temporal server process runs all four services on the data host, with its two databases in the shared Postgres instance. A Tailscale Service fronts the gRPC frontend. Every client presents a certificate from the internal certificate authority under mutual Transport Layer Security (TLS). Operators open the Web UI through the HTTPS proxy pattern that Grafana uses. An Alloy collector sends metrics, logs, and traces to the observability host.

Zero decisions remain open, because the operator answered D1 to D3. A separate deployment-specifics document, kept outside this repository, gives the value of each placeholder that the design uses.

## Decisions for tbhb

None.

## Already decided

The operator decided D1, D2, and D3, and ops decided D4 to D14, all on 2026-11-24. On 2026-11-29 tbhb reversed D9 and moved Temporal onto the shared Postgres instance, which amends D8, D9, and D11 to D14. On 2026-12-08 ops decided D15 to D17 for the host-health worker, which amends D7. [Appendix D](D-decisions.md) gives each rule, reason, and way back.

- [D1](D-decisions.md#d1-may-ops-add-a-tailnet-tag-two-tailscale-services-and-their-grants-for-temporal): yes, one new tailnet tag serves the Temporal sidecar and comes with grants and policy tests.
- [D2](D-decisions.md#d2-is-mutual-transport-layer-security-the-only-access-control-on-the-frontend): yes, mutual TLS is the only access control on the frontend for now.
- [D3](D-decisions.md#d3-what-history-shard-count-does-the-temporal-database-get): 128 history shards.
- [D4](D-decisions.md#d4-does-temporal-run-as-one-process-or-as-separate-services): one process runs all four services.
- [D5](D-decisions.md#d5-how-do-schema-setup-and-upgrades-run): a schema job runs before the server on every deploy, and upgrades move one minor version at a time.
- [D6](D-decisions.md#d6-how-does-the-web-ui-serve-the-operator): the Web UI answers through an HTTPS proxy and a Tailscale Service, read-only.
- [D7](D-decisions.md#d7-which-namespaces-exist-and-who-creates-them): ops creates `workflows` with 14 days of retention and `sandbox` and `host-health` with 1 day each. The `host-health` namespace holds the `host-health` task queue.
- [D8](D-decisions.md#d8-how-are-the-databases-backed-up): the shared instance's nightly encrypted dump covers both databases and keeps 7 daily and 4 weekly copies, and a dump precedes every upgrade.
- [D9](D-decisions.md#d9-where-does-the-temporal-database-live): the databases live in the shared Postgres instance, with no second instance.
- [D10](D-decisions.md#d10-where-do-the-credentials-live): credentials live in a new vault, and git holds only references.
- [D11](D-decisions.md#d11-how-do-operators-observe-temporal): an Alloy container in the project collects the Temporal metrics, logs, and traces, and the shared instance covers Postgres.
- [D12](D-decisions.md#d12-which-versions-run-and-how-are-they-pinned): server 1.32.2, every image pinned by digest, and the shared instance stays on a Postgres version that Temporal lists.
- [D13](D-decisions.md#d13-how-much-memory-does-each-container-get): a memory limit on each Temporal container.
- [D14](D-decisions.md#d14-does-the-server-connect-through-pgbouncer): no. Temporal connects straight to the shared instance and skips its PgBouncer.
- [D15](D-decisions.md#d15-how-does-the-host-health-worker-sweep-hosts): a schedule starts one sweep at a time, with one check per host.
- [D16](D-decisions.md#d16-which-identity-does-the-host-health-worker-use): the host-health worker has its own client leaf and identity.
- [D17](D-decisions.md#d17-how-does-the-host-health-worker-renew-its-certificate): a daily timer on the worker's host renews the leaf.

## Proposal

The data host runs one Docker Compose project, `temporal`, beside the shared Postgres instance. ops reviews and merges its files. No container publishes a host port, and the project has no Postgres of its own:

| Container | Image | Runs |
| --- | --- | --- |
| `schema` | `temporalio/admin-tools`, same version as the server | `temporal-sql-tool update-schema` once per deploy, then exits |
| `temporal` | `temporalio/server:1.32.2` | `temporal-server start` with the frontend, history, matching, and worker services in one process |
| `ui` | `temporalio/ui`, the newest release at build | The Temporal Web UI, read-only |
| `ui-tls` | `nginxinc/nginx-unprivileged`, the nginx version the observability stack pins | The HTTPS proxy in front of the UI, as Grafana's `grafana-tls` |
| `alloy` | `grafana/alloy`, the version the observability stack pins | Scrapes Temporal and container metrics and collects logs, then sends them over OpenTelemetry Protocol (OTLP) |
| `ts` | `tailscale/tailscale`, the version the other apps pin | The sidecar that hosts the frontend and UI Tailscale Services |

Renovate proposes bumps, and every image pins its digest at build. On the first deploy, use the `init` profile to set up the schemas. Nightly dumps run in the shared Postgres project.

The roles:

- **ops** runs the host, the volume, the Compose project, the deploy, the backups, the dashboards, and the alert rules. From merged code, ops runs every deploy.
- **DNS maintainer** adds the `<ui-domain>` record through the usual DNS path.
- **Administrator role** sets up the Tailscale Services after the policy change merges.
- **Gateway maintainer** points the Temporal target of the gateway at this server with a client certificate (see the event gateway design).
- **tools** runs the workflow workers, which connect the same way.
- **Operator** answered D1, D2, and D3 on 2026-11-24.

## How it works

### Process and database instance

One process runs all four services. A small number of workflows an hour, the expected load, doesn't need a split ([D4](D-decisions.md#d4-does-temporal-run-as-one-process-or-as-separate-services)). Its databases `temporal` and `temporal_visibility` live in the shared Postgres instance on the data host, each with its own role ([D9](D-decisions.md#d9-where-does-the-temporal-database-live)). An upgrade, crash, or full volume of that instance now stops Temporal too.

The first apply waits for CI. If the Postgres 19 gate fails, CI reruns it on 18.7 to see whether that version can run the same workflow and restore both databases. The shared Postgres 19 apply still requires a passing run ([D12](D-decisions.md#d12-which-versions-run-and-how-are-they-pinned)).

The volume, its sizes, and its paths belong to the shared instance and come from the deployment-specifics document.

A direct connection joins Temporal to the shared Postgres, without its PgBouncer ([D14](D-decisions.md#d14-does-the-server-connect-through-pgbouncer)).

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

ops creates `workflows` with 14 days of retention and `sandbox` and `host-health` with 1 day each, through a one-shot job ([D7](D-decisions.md#d7-which-namespaces-exist-and-who-creates-them)). The first deploy runs the `init` profile once. Every later deploy runs `schema` first, and the server starts only after it exits with success. Upgrades move one minor version at a time ([D5](D-decisions.md#d5-how-do-schema-setup-and-upgrades-run)).

### Observability

An Alloy container in the project scrapes the metrics endpoint of Temporal and container metrics. It reads the container logs of Temporal and sends everything over the existing OTLP path to Mimir and Loki. Traces from Temporal go to Tempo over OTLP. The shared instance's own collector covers Postgres. One Grafana dashboard covers the service, and alert rules route like the existing ones ([D11](D-decisions.md#d11-how-do-operators-observe-temporal)). [Appendix C](C-deployment.md#observability) lists the metrics, alerts, and health checks.

### Backups

The nightly encrypted dump job of the shared Postgres instance covers both Temporal databases and sends them to the object store on another host. A dump of both databases precedes every Temporal upgrade ([D8](D-decisions.md#d8-how-are-the-databases-backed-up)).

## Risks and unknowns

| Risk or unknown | Effect if it goes wrong | What handles it | Evidence |
| --- | --- | --- | --- |
| The CA can't issue client certificates today | No client can connect under mutual TLS | Plan step 2 changes the CA before the deploy | Existing, the documentation of the CA |
| The client-auth setting covers internode traffic too | The built-in worker service fails to reach its own frontend | Give the server its own client certificate, or mount a full config file | Unverified until the deploy |
| Leaves from the CA expire after 72 hours by default | Clients and the server fail mutual TLS within days | A renewal timer on each host, and an alert at 24 hours left | Existing lifetime, unverified renewal path |
| Every client certificate has full rights | A leaked worker key can reset or stop any workflow | Short certificate lifetimes, the tailnet grant, and a later claim mapper | New |
| Temporal shares one Postgres instance with the gateway | An upgrade, crash, full volume, or connection exhaustion of the instance stops Temporal too | The alerts of the shared instance, fixed pool maximums in Temporal, and nightly dumps that leave the host | New |

## Plan

| Step | What changes | Done when | Owner |
| --- | --- | --- | --- |
| 1 | A pull request to the tailnet policy that makes the new tag the host of the existing frontend and UI services. The same pull request adds the grants of [D1](D-decisions.md#d1-may-ops-add-a-tailnet-tag-two-tailscale-services-and-their-grants-for-temporal) and their policy tests | The policy tests accept each granted path and deny the rest | ops |
| 2 | CA change: the server name and client issuance for the gateway, workers, UI, and server | A test certificate for each client verifies against the internal root | ops |
| 3 | 1Password items in a new vault and the Connect token grant | The dry run of the deploy resolves the references | ops, with the grant from the coordinating role |
| 4 | The shared instance gains the two Temporal databases and their roles, with room in its connection limit and memory. Its nightly job backs up both databases | The `temporal` login connects directly to both databases, and the next nightly dump includes them | ops |
| 5 | `<app-directory>`, built by a Codex build run. The run writes the Compose file, the proxy and sidecar configuration, the Alloy configuration, the runtime settings file of the server, the dashboard, and offline tests | The repository's gates pass and two reviews clear the exact head | ops |
| 6 | Tailscale Services for the frontend and the UI, after step 1 merges | Both services list the sidecar as their host | Administrator role |
| 7 | DNS record for `<ui-domain>` through the usual DNS path, with an internal DNS alias to the `svc:<ui-service-name>` service address | The name resolves on the tailnet to the UI service | DNS maintainer |
| 8 | Deploy from merged main once the Postgres 19 gate has a result, following D12 | The deployment passes its health check, rerunning the schema job succeeds, and `temporal operator cluster health` succeeds through the frontend service | ops |
| 9 | Certificate renewal timers, Temporal alert rules, and the first restore drill | The drill's scratch server lists the workflows of the restored dump | ops |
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
- [E. Host-health worker](E-host-health-worker.md): the host-health worker, with its sweep, identity, and certificate renewal.
