---
type: Readme
title: The NATS role
description: Record the security debt of the NATS role, with each entry's scope, reason, and undo.
tags: [ansible, nats]
status: draft
---

<!-- cspell:words WireGuard -->

The `nats` role installs the pinned `nats-server` release and runs it as a JetStream voter under systemd. This file records the role's known breaches of the [security standard](../../../../docs/standards/security.md). Each entry gives what it covers, why it stands, and how to undo it.

## Security debt

### Plain traffic across the overlay network

- **Covers:** the client and cluster listeners and the health endpoint on `nats_bind_addr`. The template `nats.conf.j2` has no `tls` block for them. The route secret, the route URLs that hold it, JetStream replication, client traffic, and health checks cross the overlay network as plain `TCP`. WireGuard encrypts the link between hosts, but the security standard needs verified encryption on every connection, and the route secret crosses without it.
- **Reason:** the servers have no certificates yet, and issuing them is a separate change from recording this debt. WireGuard covers the link until then.
- **Undo:** issue a server certificate to each voter, and add a `tls` block to the client and cluster sections of `nats.conf.j2`. Apply the role one host at a time, and then delete this entry.

### The voter outside the container sandbox

- **Covers:** `nats.service.j2`. The voter runs straight on the host as the `nats` account. The unit sets `NoNewPrivileges`, `ProtectSystem=strict`, `ReadWritePaths`, and a memory cap. It doesn't isolate the voter's network or its process list, so a flaw in the server exposes the host.
- **Reason:** the role installs the release binary and manages it as a host service, so the voter has no container image or runtime to sandbox it.
- **Undo:** run the server in a container with dropped capabilities and a read-only root, or add the remaining `systemd` sandbox settings to the unit. Then delete this entry.

### The loopback monitoring port

- **Covers:** the port `nats_monitor_port` (`8222`), set with `-m` in `nats.service.j2` and read by the health check in `tasks/restart.yml`. The port serves plain `HTTP` with no login, so any local process can read server state and JetStream state.
- **Reason:** the restart health check needs the endpoint, and the endpoint has no login of its own.
- **Undo:** serve the endpoint on an authenticated listener or a Unix socket, and point the health check at it. Then delete this entry.

### The object store grant for every lab node

- **Covers:** the account JWTs in `nats_accounts`. Every lab node's credential can read and write the object store, so a compromised node can read and change the objects of all the others.
- **Reason:** one grant is the simplest way to give every lab node the store, and the role preloads accounts from `nats_accounts` without a per-node split.
- **Undo:** issue a user per node with the object store subjects limited to that node's own bucket, and replace the account JWTs in `nats_accounts`. Then delete this entry.
