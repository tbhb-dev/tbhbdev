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
  postgres:
    <<: *hardening
    image: postgres:16  # pin by digest at build
    user: "999:999"  # a root start needs capabilities that cap_drop removes; ops pre-owns the data directory
    mem_limit: 4g
    environment:
      POSTGRES_PASSWORD_FILE: /run/secrets/pg
      PGDATA: /var/lib/postgresql/data/pgdata
    volumes:
      - type: bind
        source: ${TEMPORAL_VOLUME:?}/pgdata
        target: /var/lib/postgresql/data/pgdata
        bind: {create_host_path: false}
      - ./.secrets/pg:/run/secrets/pg:ro
      - ${POSTGRES_LOG_DIR:?}:/var/log/postgresql
    command: ["postgres", "-c", "max_connections=200", "-c", "shared_buffers=1GB",
              "-c", "logging_collector=on", "-c", "log_destination=jsonlog",
              "-c", "log_directory=/var/log/postgresql"]
    healthcheck:
      test: ["CMD", "pg_isready", "-U", "postgres", "-d", "postgres"]
      interval: 10s
      timeout: 5s
      retries: 12

  schema:
    <<: *hardening
    image: temporalio/admin-tools:1.32.2  # pin by digest at build
    restart: "no"
    depends_on: {postgres: {condition: service_healthy}}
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
      POSTGRES_SEEDS: postgres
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
    volumes:
      - ./ui-tls.conf:/etc/nginx/conf.d/default.conf:ro
      - ./certs/ui-proxy:/etc/nginx/certs:ro
    healthcheck:
      test: ["CMD", "nginx", "-t"]

  postgres-exporter:
    <<: *hardening
    image: prometheuscommunity/postgres-exporter:v0.21.1  # pin by digest at build

  alloy:
    <<: *hardening
    image: grafana/alloy  # the observability stack's pin
    user: "999:999"  # read Postgres logs as their owner, with all capabilities dropped
    volumes:
      - ${POSTGRES_LOG_DIR:?}:/var/log/postgresql:ro

  ts:
    image: tailscale/tailscale  # the version the other apps pin
    environment:
      TS_SERVE_CONFIG: /config/serve.json
    volumes:
      - ./serve.json:/config/serve.json:ro
```

`TEMPORAL_VOLUME` is the host mount point of the dedicated volume. ops creates its `pgdata` subdirectory and owns it as the Postgres user. If that subdirectory is missing, the bind fails. On the host, `.secrets/pg` comes from the secret item for the Postgres superuser, readable by that user, and `.secrets/temporal.env` comes from the item for the app role, with `POSTGRES_USER`, `POSTGRES_PWD`, and `SQL_PASSWORD` for the schema tool.

`POSTGRES_LOG_DIR` is a small mounted log volume, writable by Postgres. Alloy runs as the same user ID 999 to read the mode 0600 logs through its read-only mount, with all capabilities dropped.

Before the first `init` or `schema` job, ops runs a first-run `psql -U postgres -d postgres` step inside the `postgres` container as user ID 999. It runs `SET password_encryption = 'scram-sha-256'`, then `CREATE ROLE temporal LOGIN CREATEDB PASSWORD :'temporal_password'`, `CREATE ROLE temporal_exporter LOGIN PASSWORD :'exporter_password'`, and `GRANT pg_monitor TO temporal_exporter`. The deploy supplies the two `psql` password variables from each role's own secret item. Inside the SQL, they appear as quoted literals.

Step 5 writes `schema-job.sh`: on the first deploy the `init` job runs `temporal-sql-tool --plugin postgres12 --ep postgres -p 5432 -u temporal --db <database> create` and `setup-schema -v 0.0` with the same connection flags for both databases. The schema job runs `temporal-sql-tool --plugin postgres12 --ep postgres -p 5432 -u temporal --db <database> update-schema -d /etc/temporal/schema/postgresql/v12/<schema>/versioned` for `temporal` (schema `temporal`) and `temporal_visibility` (schema `visibility`), then exits with the command's status. That job uses the app role and password from the environment. The Postgres health check runs `pg_isready`, satisfying the schema job's `service_healthy` dependency.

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

Git holds secret references and nothing else. The vault has five items, which are the Postgres superuser, the `temporal` role, the exporter's role, the object store key, and the backup passphrase. The deployment-specifics document gives the name of each reference. Postgres uses Salted Challenge Response Authentication Mechanism (SCRAM) authentication for every role. Certificates come from the internal CA, and each private key stays on the host that uses it.

## Certificate renewal

CA leaves last 72 hours by default. A systemd timer on the data host renews the server and UI client certificates every 24 hours, and the server reloads them through `TEMPORAL_TLS_REFRESH_INTERVAL`. The gateway and the workers renew their own. The `<ui-domain>` certificate for the proxy renews the way Grafana's does.

## Observability

Alloy in the project collects everything and sends it over the OpenTelemetry Protocol (OTLP) to the observability host's receiver, with a queue on disk.

| Signal | Source | Destination |
| --- | --- | --- |
| Metrics | `temporal:8000/metrics`, `postgres-exporter:9187/metrics`, `cAdvisor` for the containers, and file system metrics for the Temporal volume | Mimir |
| Logs | Postgres `jsonlog` files from the mounted log volume, and the Temporal server's logs from Docker | Loki |
| Traces | The server's OpenTelemetry spans | Tempo |

Some series to watch: `service_requests`, `service_latency`, `persistence_latency`, `persistence_errors`, `no_poller_tasks`, task queue backlog, `pg_database_size_bytes`, and `pg_stat_activity_count` against `max_connections`. Because Temporal documents names without the suffixes its Prometheus reporter adds, step 5 reads the exposed names before it writes the alert rules.

One dashboard, `Temporal`, shows the server, Postgres, and container panels. ops builds it live in Grafana, then backports its JSON into the dashboard files of the observability stack.

| Alert | Condition | For |
| --- | --- | --- |
| Instance down | `up` is 0 for the server or the exporter | 5 minutes |
| Volume fill | The Temporal volume or the volume group's free space below 15% | 30 minutes |
| Backup failure | No successful backup for 36 hours, or a failed last run | Immediately |
| Connection saturation | Postgres connections over 80% of `max_connections` | 10 minutes |
| Persistence latency | The ninety-fifth percentile of `persistence_latency` over 1 second | 10 minutes |
| Task backlog | Task queue backlog growing with no polling workers | 15 minutes |

The health gate of the deploy waits until every long-running container reports `running` and `healthy` in `docker compose ps`, as the observability role's health tasks do. For the server, the Compose check uses the image's Alpine `nc` for a TCP check of `temporal:7233`. Separately, the deploy runs `temporal operator cluster health` from the matching `temporalio/admin-tools:1.32.2` image on the Compose project network, mounting the UI client certificate directory read-only at `/certs` and passing `--address temporal:7233 --tls --tls-ca-path /certs/ca.pem --tls-cert-path /certs/client.pem --tls-key-path /certs/client-key.pem --tls-server-name temporal`. The server image lacks a Temporal command-line tool.

## Backups

1. A systemd timer runs `pg_dump -Fc` on each database as the app role and `pg_dumpall --roles-only` as the Postgres superuser at night, from a Postgres 16 container on the project network. Each role's password comes from its existing secret item. The app role can't read `pg_authid` for the roles dump.
2. It encrypts the files with the backup passphrase and writes a checksum beside each one.
3. It uploads them to the Temporal bucket in the object store, on another host.
4. The bucket's expiry rules keep 7 daily and 4 weekly sets.
5. A status timer reports the last result over OTLP, and the backup alert reads it.

Before each upgrade, ops runs a `CHECKPOINT`. It takes a capped snapshot of the Temporal volume and removes the snapshot within 24 hours after the checks pass. A same-disk snapshot never counts as a backup.

## Restore drill

On a scratch machine with Docker, the drill downloads the newest set. It checks and decrypts the set. Then it loads the roles file with `psql` into a fresh Postgres 16 first, because `pg_dump` omits cluster-wide roles. The drill then reinstalls each role's current SCRAM verifier from the credential store with `ALTER ROLE ... PASSWORD`, replacing any stale verifier in the dump, and restores the databases with `pg_restore`. Against the restore, it starts the same server version with `NUM_HISTORY_SHARDS=128` and no tailnet access, and the drill passes when `temporal workflow list --namespace workflows` returns the dumped workflows.

## Deployment placeholders

Each name in angle brackets below stands for a deployment value that this design leaves out. A separate deployment-specifics document, kept outside this repository, gives the value of each. Each placeholder has the same value in every file.

| Placeholder | What it stands for | Used in |
| --- | --- | --- |
| `<ui-domain>` | The public DNS name that serves the Web UI over HTTPS, and the name on the proxy's certificate | [README](README.md), [C-deployment](C-deployment.md), [D-decisions](D-decisions.md) |
| `<ui-service-name>` | The name of the UI Tailscale Service, which is also the UI's label on the tailnet | [README](README.md), [C-deployment](C-deployment.md), [D-decisions](D-decisions.md) |
| `<frontend-service-name>` | The name of the frontend Tailscale Service that clients dial | [C-deployment](C-deployment.md) |
| `<grafana-domain>` | The public DNS name that serves Grafana, the pattern the UI copies | [README](README.md), [A-evidence](A-evidence.md) |
| `<app-directory>` | The directory in the operations tree that holds the Compose project and its configuration | [README](README.md) |

The names `<db>`, `<database>`, and `<schema>` in the schema commands are command templates that the tool fills in. They aren't deployment values.
