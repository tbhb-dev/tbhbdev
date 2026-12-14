---
type: Design Appendix
title: Self-hosted Temporal server deployment
description: The Compose sketch, ports, credentials, observability, and backups of the Temporal server.
tags: [temporal, deployment, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Temporal server deployment

Back to [the design](README.md).

This appendix sketches what plan step 5 builds. The build run writes the real files, and its tests check them. A separate deployment-specifics document, kept outside this repository, gives the value of each placeholder in [Deployment placeholders](#deployment-placeholders).

## Compose sketch

The sketch follows the other apps' pattern: digest pins, `cap_drop: [ALL]`, `no-new-privileges`, a memory and process limit on each container, no `ports:`, and one network.

```yaml
name: temporal

x-hardening: &hardening
  cap_drop: [ALL]
  security_opt: [no-new-privileges:true]

services:
  schema:
    <<: *hardening
    image: temporalio/admin-tools:1.32.2  # pin by digest at build
    mem_limit: 256m
    restart: "no"
    volumes:
      - ./schema-job.sh:/etc/temporal/schema-job.sh:ro
    env_file: ./.secrets/temporal.env
    command: ["sh", "/etc/temporal/schema-job.sh"]

  temporal:
    <<: *hardening
    image: temporalio/server:1.32.2  # pin by digest at build
    mem_limit: 2g
    depends_on: {schema: {condition: service_completed_successfully}}
    volumes:
      - ./certs/server:/certs:ro
    env_file: ./.secrets/temporal.env
    environment:
      DB: postgres12
      NUM_HISTORY_SHARDS: "128"          # D3, fixed after first start
      PROMETHEUS_ENDPOINT: ":8000"  # project network only
      TEMPORAL_TLS_REQUIRE_CLIENT_AUTH: "true"
      TEMPORAL_TLS_SERVER_CERT: /certs/server.pem
      TEMPORAL_TLS_SERVER_KEY: /certs/server-key.pem
      TEMPORAL_TLS_SERVER_CA_CERT: /certs/ca.pem
      TEMPORAL_TLS_FRONTEND_CERT: /certs/server.pem
      TEMPORAL_TLS_FRONTEND_KEY: /certs/server-key.pem
      TEMPORAL_TLS_CLIENT1_CA_CERT: /certs/ca.pem
      TEMPORAL_TLS_CLIENT2_CA_CERT: /certs/ca.pem
      TEMPORAL_TLS_INTERNODE_SERVER_NAME: temporal
      TEMPORAL_TLS_FRONTEND_SERVER_NAME: temporal
      TEMPORAL_TLS_REFRESH_INTERVAL: 1m
      TEMPORAL_ALLOW_NO_AUTH: "true"     # D2
      OTEL_TRACES_EXPORTER: otlp
      OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4317
    healthcheck:
      test: ["CMD", "nc", "-z", "-w", "2", "temporal", "7233"]
      interval: 10s
      timeout: 5s
      retries: 12

  ui:
    <<: *hardening
    image: temporalio/ui  # newest release at build, pin by digest
    mem_limit: 256m
    volumes:
      - ./certs/ui-client:/certs:ro
    environment:
      TEMPORAL_ADDRESS: temporal:7233
      TEMPORAL_TLS_CA: /certs/ca.pem
      TEMPORAL_TLS_CERT: /certs/client.pem
      TEMPORAL_TLS_KEY: /certs/client-key.pem
      TEMPORAL_TLS_SERVER_NAME: temporal
      TEMPORAL_TLS_ENABLE_HOST_VERIFICATION: "true"
      TEMPORAL_DISABLE_WRITE_ACTIONS: "true"

  ui-tls:
    <<: *hardening
    image: nginxinc/nginx-unprivileged  # the observability stack's nginx version, pin by digest at build
    mem_limit: 256m
    volumes:
      - ./ui-tls.conf:/etc/nginx/conf.d/default.conf:ro
      - ./certs/ui-proxy:/etc/nginx/certs:ro
    healthcheck:
      test: ["CMD", "nginx", "-t"]

  alloy:
    <<: *hardening
    image: grafana/alloy  # the observability stack's pin
    mem_limit: 512m

  ts:
    <<: *hardening
    image: tailscale/tailscale  # the version the other apps pin
    mem_limit: 256m
    environment:
      TS_SERVE_CONFIG: /config/serve.json
    volumes:
      - ./serve.json:/config/serve.json:ro
```

| Container | Memory limit (D13) |
| --- | --- |
| Server | 2G |
| Alloy | 512M |
| UI, proxy, and sidecar | 256M each |
| One-shot jobs | 256M each |

Connection settings for the server and the `schema` and `init` jobs come from `.secrets/temporal.env`. Set `POSTGRES_SEEDS=<shared-postgres-host>` and `DB_PORT=5432`. In the shared Postgres project, publish port 5432 on an address the Temporal project network can reach. Limit access to approved clients. This connects straight to Postgres and skips PgBouncer ([D14](D-decisions.md#d14-does-the-server-connect-through-pgbouncer)). Set `POSTGRES_USER=temporal`. Pass its password as `POSTGRES_PWD` for the server and `SQL_PASSWORD` for the jobs.

Before the first deploy, ops connects with `psql` as the shared instance's administrative role. Run `SET password_encryption = 'scram-sha-256'` and `CREATE ROLE temporal LOGIN PASSWORD :'temporal_password'`, using the password from the vault. Then run `CREATE ROLE temporal_visibility NOLOGIN`, grant `temporal` membership in `temporal_visibility` so the login can manage both schemas, and create the `temporal` and `temporal_visibility` databases with their matching roles as owners. The `temporal` login operates without `CREATEDB`.

As a pre-deploy check, connect from the Temporal project network as `temporal` and run `SELECT 1` against both databases. Step 5 writes `schema-job.sh`. On every deploy, the schema job runs `temporal-sql-tool --plugin postgres12 --ep "$POSTGRES_SEEDS" -p "$DB_PORT" -u temporal --db <database> update-schema -d /etc/temporal/schema/postgresql/v12/<schema>/versioned` against `temporal` (schema `temporal`) and `temporal_visibility` (schema `visibility`). When `schema_version` doesn't exist yet on a pre-provisioned empty database, the schema job runs `setup-schema -v 0.0` with the same connection flags and retries `update-schema` for that database. Both updates must succeed.

Inside the project, the server keeps its default ports: 7233 to 7239 for gRPC and 6933 to 6939 for membership. The network hides them from everything outside it. Together, the frontend and internode blocks take their client-auth setting from one server variable. Its `server.pem` has both server and client usages and the Compose service name `temporal` as a subject alternative name. The template also uses it for internode connections and for client connections from the built-in worker. On its side, the UI mounts its own client certificate and key and verifies the frontend certificate against the name `temporal` in that certificate. Step 2 includes the name of the frontend service in the server certificate for remote clients.

## Sidecar services

| Service | Port on the tailnet | Forward | Transport Layer Security ends at |
| --- | --- | --- | --- |
| Frontend | TCP 7233 | Raw TCP to `temporal:7233` | The Temporal server, which checks the client certificate |
| Web UI | TCP 443 | Raw TCP to `ui-tls:8443` | The `ui-tls` proxy, with the `<ui-domain>` certificate |

The `ui-tls` proxy uses the unprivileged nginx image so it runs as a non-root user with all capabilities dropped. It follows the `grafana-tls` pattern of the observability stack, with a read-only certificate directory, container port 8443, and a Compose health check that runs `nginx -t`. ops makes the certificate files readable by the proxy's user.

Step 5 writes `ui-tls.conf` with this listener and `serve.json` with these service forwards:

```nginx
server {
    listen 8443 ssl;
    server_name <ui-domain>;
    ssl_certificate /etc/nginx/certs/server.pem;
    ssl_certificate_key /etc/nginx/certs/server-key.pem;
    location / { proxy_pass http://ui:8080; }
}
```

```json
{
  "Services": {
    "svc:<frontend-service-name>": {"TCP": {"7233": {"TCPForward": "temporal:7233"}}},
    "svc:<ui-service-name>": {"TCP": {"443": {"TCPForward": "ui-tls:8443"}}}
  }
}
```

## Credentials

The Temporal vault has three items for deployment configuration.

- The password for the `temporal` role.
- The object store key.
- The backup passphrase.

Git stores the references listed in the deployment-specifics document. The shared instance manages its Postgres superuser and exporter credentials. Postgres uses Salted Challenge Response Authentication Mechanism (SCRAM) authentication for every login role.

## First-apply certificates

Before issuing leaves, confirm access to the CA and write access to the Temporal vault. The deployment settings supply the frontend DNS name and the two client identities. Run the command with `step`, OpenSSL, and `tbhbdev` on your path. Pass the trusted root and the provisioner that serves the CA leaf template.

```bash
python3 ops/apps/temporal/issue-certificates.py \
  --ca-url "$CA_URL" --root "$CA_ROOT" \
  --provisioner "$CA_PROVISIONER" \
  --provisioner-password-file "$CA_PROVISIONER_PASSWORD_FILE" \
  --frontend "$TEMPORAL_FRONTEND_DNS" \
  --ui-identity "$TEMPORAL_UI_IDENTITY" \
  --proof-identity "$TEMPORAL_PROOF_IDENTITY"
```

Before writing the `certificate` and `private-key` fields, the command checks the chain and key match for all three leaves. For the server leaf, the names are `temporal` and the frontend DNS name, and the usages are server and client. Each client leaf has a distinct identity. The UI proxy uses its separate HTTPS certificate.

Run one issuance at a time. If a vault write fails, check which items the command created before rerunning. To roll back, revoke the issued leaves at the CA and delete their vault items through `tbhbdev secret`. Keep private keys out of logs and notes.

## Certificate renewal

CA leaves last 72 hours by default. A systemd timer on the data host renews the server and UI client certificates every 24 hours, and the server reloads them through `TEMPORAL_TLS_REFRESH_INTERVAL`. The gateway and the workers renew their own. The `<ui-domain>` certificate for the proxy renews the way Grafana's does.

## Observability

Alloy in the project sends the signals below to the observability host over the OpenTelemetry Protocol (OTLP), with a queue on disk. For both Temporal databases, the shared instance's collector provides Postgres metrics and logs. It also collects file system metrics for the shared data volume ([D11](D-decisions.md#d11-how-do-operators-observe-temporal)).

| Signal | Source | Destination |
| --- | --- | --- |
| Metrics | `temporal:8000/metrics` and `cAdvisor` for the containers | Mimir |
| Logs | The Temporal server's logs from Docker | Loki |
| Traces | The server's OpenTelemetry spans | Tempo |

Watch `service_requests`, `service_latency`, `persistence_latency`, `persistence_errors`, `no_poller_tasks`, and task queue backlog. Temporal documents the series names without the suffixes its Prometheus reporter adds. Step 5 reads the exposed names before it writes the alert rules.

In Grafana, the `Temporal` dashboard shows server and container panels and links to the shared instance's dashboard for Postgres panels. ops builds it live, then backports its JSON into the dashboard files of the observability stack.

| Alert | Condition | For |
| --- | --- | --- |
| Server down | `up` is 0 for the Temporal server | 5 minutes |
| Persistence latency | The ninety-fifth percentile of `persistence_latency` over 1 second | 10 minutes |
| Task backlog | Task queue backlog growing with no polling workers | 15 minutes |

For Postgres downtime, volume fill, backup failure, and connection saturation, use the shared instance's alerts. They include the connections from Temporal.

The health gate of the deploy waits until every long-running container reports `running` and `healthy` in `docker compose ps`, as the observability role's health tasks do. For the server, the Compose check uses the image's Alpine `nc` for a TCP check of `temporal:7233`. Separately, the deploy runs `temporal operator cluster health` from the matching `temporalio/admin-tools:1.32.2` image on the Compose project network, mounting the UI client certificate directory read-only at `/certs` and passing `--address temporal:7233 --tls --tls-ca-path /certs/ca.pem --tls-cert-path /certs/client.pem --tls-key-path /certs/client-key.pem --tls-server-name temporal`. The server image lacks a Temporal command-line tool.

For the production web UI, use the `temporal` name in `tbhb.cloud`. Verify DNS and HTTPS from a client on the private network. [Web UI checks](../../../apps/dns/README.md#checks)

## Backups

Each night, the shared Postgres instance's dump job backs up `temporal` and `temporal_visibility` in custom format (`pg_dump -Fc`) along with the roles. It uploads the encrypted files to the object store, then publishes `SHA256SUMS` alongside them. The store keeps 7 daily and 4 weekly copies ([D8](D-decisions.md#d8-how-are-the-databases-backed-up)).

Before each Temporal upgrade, run an extra `pg_dump -Fc` for each database. Upgrade one minor version at a time, schema first. For a rollback, stop Temporal and restore both databases from the pre-upgrade dumps before starting the previous server version. Delete both dumps within 24 hours of a successful upgrade check.

## Restore drill

Run the drill after the first backup. Repeat it after each Temporal minor upgrade.

On a scratch machine with Bash, Docker Compose, and isolated bridge support, install `age`, `sha256sum`, `openssl`, and `jq`. Download `SHA256SUMS`, `roles.sql.age`, `temporal.dump.age`, and `temporal_visibility.dump.age` from the latest completed nightly set into one directory.

```bash
ops/apps/temporal/restore-drill.sh "$dump_directory" "$age_identity"
```

After verifying the encrypted files, the drill decrypts them and loads the roles into a fresh Postgres 19 cluster. It sets a scratch password for the Temporal login and restores both databases with `pg_restore`. The server pinned in Compose runs on an isolated Docker bridge with 128 history shards.

Success requires a workflow from `temporal workflow list --namespace factory`. Cleanup removes the decrypted dumps, scratch containers, database volume, and network on exit.

## Deployment placeholders

Each name in angle brackets below stands for a deployment value that this design leaves out. A separate deployment-specifics document, kept outside this repository, gives the value of each. Each placeholder has the same value in every file.

| Placeholder | What it stands for | Used in |
| --- | --- | --- |
| `<shared-postgres-host>` | The host name that reaches port 5432 of the shared Postgres instance from the Temporal network | [C-deployment](C-deployment.md) |
| `<ui-domain>` | The DNS name that serves the web UI over HTTPS and appears on the proxy's certificate | [README](README.md), [C-deployment](C-deployment.md), [D-decisions](D-decisions.md) |
| `<ui-service-name>` | The name of the UI Tailscale Service, which is also the UI's label on the tailnet | [README](README.md), [C-deployment](C-deployment.md), [D-decisions](D-decisions.md) |
| `<frontend-service-name>` | The name of the frontend Tailscale Service that clients dial | [C-deployment](C-deployment.md) |
| `<grafana-domain>` | The public DNS name that serves Grafana, the pattern the UI copies | [README](README.md), [A-evidence](A-evidence.md) |
| `<app-directory>` | The directory in the operations tree that holds the Compose project and its configuration | [README](README.md) |

The names `<db>`, `<database>`, and `<schema>` in the schema commands are command templates that the tool fills in. They aren't deployment values.
