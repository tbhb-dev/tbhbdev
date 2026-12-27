---
type: Readme
title: The NATS role
description: Record the security debt and the observability exceptions of the NATS role, with each entry's scope, reason, and undo.
tags: [ansible, nats]
status: draft
---

<!-- cspell:words WireGuard natsnet -->

The `nats` role installs the pinned `nats-server` release and runs it as a JetStream voter under systemd. The `single` host class instead runs one server, not clustered, with JetStream in a container, beside any other server on the host. This file records the role's known breaches of the [security standard](../../../../docs/standards/security.md). Each entry gives what it covers, why it stands, and how to undo it.

## Start storage servers at boot

The storage role installs `/usr/local/bin/nats-start-on-boot.sh`. At boot, the script checks for the overlay address before trying Docker. It retries every five seconds if the address is missing or Docker fails to start the container, and exits unsuccessfully after 60 attempts.

On each storage server, open **Task Scheduler** in DiskStation Manager and choose **Create > Triggered Task > User-defined script**. Set the user to **root** and the event to **Boot-up**. Enable the task with this command.

```sh
/bin/sh /usr/local/bin/nats-start-on-boot.sh
```

After a cold restart of one storage server, check that the task succeeded and run these commands on that server. Use the configured port if it differs from `8222`. Confirm that the route list includes the expected voters before restarting another storage server.

```sh
curl -fsS http://127.0.0.1:8222/healthz
curl -fsS http://127.0.0.1:8222/routez
```

## Security debt

### Plain traffic across the overlay network

**Covers:** the client and cluster listeners and the health endpoint on `nats_bind_addr`. The template `nats.conf.j2` has no `tls` block for them. The route secret, the route URLs that hold it, JetStream replication, client traffic, and health checks cross the overlay network as plain `TCP`. WireGuard encrypts the link between hosts, but the security standard needs verified encryption on every connection, and the route secret crosses without it.

**Reason:** the servers have no certificates yet, and issuing them is a separate change from recording this debt. WireGuard covers the link until then.

**Undo:** issue a server certificate to each voter, and add a `tls` block to the client and cluster sections of `nats.conf.j2`. Apply the role one host at a time, and then delete this entry.

### The voter outside the container sandbox

**Covers:** `nats.service.j2`. The voter runs straight on the host as the `nats` account. The unit sets `NoNewPrivileges`, `ProtectSystem=strict`, `ReadWritePaths`, and a memory cap. It doesn't isolate the voter's network or its process list, so a flaw in the server exposes the host.

**Reason:** the role installs the release binary and manages it as a host service, so the voter has no container image or runtime to sandbox it.

**Undo:** run the server in a container with dropped capabilities and a read-only root, or add the remaining `systemd` sandbox settings to the unit. Then delete this entry.

### The loopback monitoring port

**Covers:** the port `nats_monitor_port` (`8222`), set with `-m` in `nats.service.j2` and read by the health check in `tasks/restart.yml`. The port serves plain `HTTP` with no login, so any local process can read server state and JetStream state.

**Reason:** the restart health check needs the endpoint, and the endpoint has no login of its own.

**Undo:** serve the endpoint on an authenticated listener or a Unix socket, and point the health check at it. Then delete this entry.

### The object store grant for every lab node

**Covers:** the account JWTs in `nats_accounts`. Every lab node's credential can read and write the object store, so a compromised node can read and change the objects of all the others.

**Reason:** one grant is the simplest way to give every lab node the store, and the role preloads accounts from `nats_accounts` without a per-node split.

**Undo:** issue a user per node with the object store subjects limited to that node's own bucket, and replace the account JWTs in `nats_accounts`. Then delete this entry.

## Observability exceptions

### The text server log

**Covers:** `/var/log/nats/nats.log` on a voter. The server writes text lines, such as `[1234] 2026/12/08 10:00:00.123456 [INF] Server is ready`, and has no `JSON` log option. The observability standard has services export OpenTelemetry Protocol log records. A voter's second Alloy (`nats-alloy.service`) reads the file instead and parses each line with a regular expression, which sets the record's time and body and puts the level in structured metadata. A line that doesn't match goes out with its text unchanged and the file's own time. Alloy runs as the `nats` account, which can read the file, and listens on `127.0.0.1:12346` beside the host's own Alloy. It writes state to `/var/lib/nats-alloy`. A voter must set `nats_otlp_endpoint` for its metrics and logs to reach the collector. When the variable is unset or empty, the role skips the exporter and Alloy and prints a warning that names it.

**Reason:** the server can't write structured logs, and wrapping it in a parser would add a process to each voter.

**Undo:** delete this entry when a server release writes `JSON` logs, and drop the parse stage from `nats-alloy.alloy.j2`.

**Not covered yet:** the storage host class runs the server in a container and logs to standard error, so it has no exporter or Alloy. For the storage entry point of `host_alloy`, an exporter `nats-exporter` on the Docker network `natsnet` and a log file must exist first.
