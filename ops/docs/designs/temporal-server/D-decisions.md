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

### D17: how does the host-health worker renew its certificate?

- **Decided:** 2026-12-08, by ops.
- **Rule:** a systemd timer on the worker's host renews the leaf every 24 hours and writes it to `<certificate-directory>`, the same path the other workers use. The worker reloads the files without a restart. [Appendix E](E-host-health-worker.md#renewal-path) gives the steps.
- **Why:** leaves last 72 hours. A daily renewal leaves room for two failed runs, and the alert at 24 hours of life left catches a stuck timer.
- **Undo:** two-way door. Change the timer or its interval in a reviewed pull request.
- **Record:** the pull request that adds this decision.

### D16: which identity does the host-health worker use?

- **Decided:** 2026-12-08, by ops.
- **Rule:** the worker presents its own client leaf from the internal certificate authority. The leaf has the identity `<host-health-identity>`, and no other client shares it. The leaf has the same rights as every valid client certificate under [D2](#d2-is-mutual-transport-layer-security-the-only-access-control-on-the-frontend).
- **Why:** a distinct identity lets ops revoke this worker alone and tell its requests apart in the server logs.
- **Undo:** two-way door. Issue a new leaf with another identity.
- **Record:** the pull request that adds this decision.

### D15: how does the host-health worker sweep hosts?

- **Decided:** 2026-12-08, by ops.
- **Rule:** a schedule in the `host-health` namespace starts one sweep every `<sweep-interval>`. The sweep checks each host in `<host-list-path>` once, with one activity per host. A failed or timed-out check marks that host unhealthy and the sweep goes on. The schedule skips a start while the previous sweep still runs.
- **Why:** one activity per host keeps one dead host from hiding the others, and skipping overlaps keeps the load of the sweep bounded.
- **Undo:** two-way door. Pause or delete the schedule.
- **Record:** the pull request that adds this decision.

### D14: does the server connect through PgBouncer?

- **Decided:** 2026-11-24, by ops. Amended 2026-11-29, when tbhb moved Temporal onto the shared Postgres instance.
- **Rule:** no. Temporal connects straight to the Postgres port of the shared instance and skips its PgBouncer, so this design has no PgBouncer exporter. The pool maximums of Temporal count against the connection limit of the shared instance.
- **Why:** the connection pools of Temporal have fixed maximums in its persistence config, and the server stays within them. PgBouncer would add a hop for no gain.
- **Undo:** two-way door. Point `POSTGRES_SEEDS` at PgBouncer later.
- **Record:** the pull request that amends this decision.

### D13. How much memory does each container get?

- **Decided:** 2026-11-24, by ops. Amended 2026-11-29.
- **Rule:** the server gets 2G, and Alloy gets 512M. The UI, the proxy, and the sidecar get 256M each, and the one-shot jobs get 256M. This project has no Postgres container. The memory of the databases comes from the budget of the shared Postgres instance, which grows by the share that Temporal needs. Nobody has measured these, and plan step 8 checks peak use against them.
- **Why:** limits keep Temporal containers from starving the shared Postgres instance on the same host, and the shared instance sizes its own memory for both workloads.
- **Undo:** two-way door. Change a limit in a reviewed pull request.
- **Record:** the pull request that amends this decision.

### D12. Which versions run, and how are they pinned?

- **Decided:** 2026-11-24, by ops. Amended 2026-11-29.
- **Rule:** the Temporal server and `admin-tools` images at 1.32.2, the UI at its newest release at build, and nginx and Alloy at the versions the observability stack pins. Every image pins its digest at build. Renovate proposes bumps, and ops merges the server and `admin-tools` bumps together. The first apply waits for `//ops/apps/temporal:postgres19_gate_test` in CI. Ops checks that CI selected the target for the image and Temporal versions going into the apply. Shared Postgres 19 is the default (`temporal_postgres_backend: postgres19`, using `temporal_postgres_host`): on success, ops records the CI run ID of the passing gate in `temporal_postgres19_passed_run`. Dedicated Postgres 16 is an explicit opt-in (`temporal_postgres_backend: postgres16`). After a gate failure, ops records the CI run ID in `temporal_postgres19_failed_run` alongside the dedicated endpoint in `temporal_dedicated_postgres_host`, and the playbook wires that endpoint to `temporal_postgres_host` for that path. The playbook rejects contradictory evidence (such as both run IDs, a failed run on the default path, or a passed run on the dedicated path), and a missing, pending, skipped, or cancelled result leaves real applies waiting.
- **Verification** starts with a build of the shared image and schema setup on it. A completed workflow must survive the dump and restore of both databases. A failure triggers the same test on Postgres 18.7. Ops uses the rerun to decide whether to move the shared image to 18.7. The Postgres 19 result stays failed.
- **Undo:** two-way door, inside the upgrade rules of D5.
- **Record:** the pull request that amends this decision.

### D11: how do operators observe Temporal?

- **Decided:** 2026-11-24, by ops. Amended 2026-11-29.
- **Rule:** an Alloy container in the project, with no scrape port outside it.
  - **Metrics:** server-side metrics of Temporal and container metrics through `cAdvisor` go to Mimir over the OpenTelemetry Protocol (OTLP). The Postgres exporter and the file system metrics of the data volume belong to the shared Postgres instance and its own collector, which already cover the two Temporal databases.
  - **Logs:** the standard output of Temporal goes to Loki through Alloy. The Postgres logs come from the shared instance.
  - **Traces:** the server exports OpenTelemetry spans over OTLP to Tempo, through its `OTEL_` environment variables.
  - **Dashboard:** one Grafana dashboard, built live and then backported into the dashboard files of the observability stack as the capacity dashboards were.
  - **Alerts:** alert-routing through the existing notification policy covers server down, persistence latency, and task backlog. The alerts of the shared Postgres instance cover instance down, volume fill, backup failure, and connection saturation, and they count the connections of Temporal.
  - **Health:** health checks in Compose on every long-running container, which the health gate of the deploy reads as the gate of the observability role does.
- **Why:** it matches the shared Postgres design and keeps the scrape inside the project network. One path sends the Postgres signals to Mimir and Loki.
- **Undo:** two-way door. Remove the Alloy container and the dashboard.
- **Record:** the pull request that amends this decision.

### D10. Where do the credentials live?

- **Decided:** 2026-11-24. Ops decided on the vault and its items. The coordinating role sets the grant for the Connect token under the operator's standing authorization of 2026-11-12, in its own decision entry.
- **Rule:** a new vault stores the Postgres passwords and the object store key. It also stores the backup passphrase. The deploy resolves secret references into files mode 0600, and git stores only the references. Certificates come from the internal CA, never from 1Password.
- **Undo:** two-way door. Revoke the token's grant and drop the vault.
- **Record:** the pull request that adds this decision.

### D9: where does the Temporal database live?

- **Decided:** 2026-11-24, by ops. Reversed 2026-11-29 by tbhb: the first decision chose a dedicated Postgres instance.
- **Rule:** the shared Postgres instance on the data host hosts the databases `temporal` and `temporal_visibility`, each with its own role. This design has no Postgres container and no Temporal logical volume. The deployment-specifics document states sizes and paths.
- **Why:** one instance is less work to run than two, and the gateway and Temporal share one set of operations. An upgrade, a crash, or a full volume of the shared instance now stops Temporal too, and the two workloads share one connection limit.
- **Undo:** two-way door until data grows. Dump the two databases and restore them into a dedicated instance.
- **Record:** the pull request that amends this decision.

### D8. How are the databases backed up?

- **Decided:** 2026-11-24, by ops. Amended 2026-11-29.
- **Rule:** the nightly encrypted dump job of the shared Postgres instance covers `temporal` and `temporal_visibility` in custom format, plus the roles. The dumps go to the object store on another host, which keeps 7 daily copies and 4 weekly copies. An extra `pg_dump` of both Temporal databases precedes every Temporal upgrade, and goes away within 24 hours of the checks passing. A restore drill that lists the workflows follows the first backup and every minor upgrade of Temporal.
- **Why:** a dump restores into a fresh instance anywhere, and the object store runs on another host. A snapshot of the shared volume would cover the gateway data too, so the pre-upgrade copy is a dump of the two databases.
- **Undo:** two-way door. Stop the job for these databases and delete their dumps.
- **Record:** the pull request that amends this decision.

### D7. Which namespaces exist, and who creates them?

- **Decided:** 2026-11-24, by ops. Amended 2026-12-08.
- **Rule:** ops creates `workflows` with 14 days of retention and `sandbox` and `host-health` with 1 day each, through a one-shot job that skips a namespace that already exists. Archival stays off. The host-health worker polls the `host-health` task queue in the `host-health` namespace ([Appendix E](E-host-health-worker.md)).
- **Undo:** two-way door. Change the retention, or delete a namespace.
- **Record:** the pull request that amends this decision.

### D6. How does the web UI serve the operator?

- **Decided:** 2026-11-24, by ops.
- **Rule:** the UI answers at `<ui-domain>` and at the tailnet label `<ui-service-name>`. Both go through an nginx HTTPS proxy in the project and the UI Tailscale Service, the same pattern as Grafana. The DNS record goes through the usual DNS path. Write actions stay off, and the UI connects to the frontend with its own client certificate.
- **Why:** one pattern for every web UI, and a read-only UI behind a narrow grant leaves workflow changes to clients with certificates.
- **Undo:** two-way door. Remove the record and the service.
- **Record:** the pull request that adds this decision.

### D5. How do schema setup and upgrades run?

- **Decided:** 2026-11-24, by ops.
- **Rule:** the `init` profile runs `temporal-sql-tool create` and `setup-schema` once. Every deploy runs `update-schema` on both databases, and the server starts only after it exits with success. Upgrades move one minor version at a time, schema first.
- **Undo:** two-way door for the process. A schema change goes forward only, and the pre-upgrade dump of D8 is the way back.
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

### D1. May ops add a tailnet tag, two Tailscale services, and their grants for Temporal?

- **Decided:** 2026-11-24, by the operator, through the coordination pane.
- **Rule:** yes, as recommended. The tailnet policy on main already defines the frontend service on TCP 7233 and the UI service on TCP 443, with grants and tests for the operator and the operator's devices. This adds one new tag for the Temporal sidecar, approved as the host of both services, and grants with policy tests: the host of the event gateway and the agent hosts connect to the frontend, and the data host connects to the object store for backups.
- **Why:** as for the CA and the 1Password Connect apps, the sidecar is the only way in. A new tag or grant needs the operator's decision before the policy change merges.
- **Undo:** two-way door. Revert the policy pull request, and the next apply removes the grants.
- **Record:** the pull request that adds this decision.
