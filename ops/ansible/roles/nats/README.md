---
type: Readme
title: The NATS role
description: Record the security debt of the nats role, with each entry's scope, reason, and undo.
tags: [ansible, nats, security]
status: draft
---

<!-- cspell:words WireGuard -->

The `nats` role installs the pinned `nats-server` release and runs it as a JetStream voter under systemd. This file records the role's known breaches of the [security standard](../../../../docs/standards/security.md). Each entry gives what it covers, the reason it stands, and the undo.

## Security debt

### Plain traffic across the overlay network

- **Covers:** the client, cluster, and monitor listeners on `nats_bind_addr`, and `nats.conf.j2`, which sets no `tls` block for any of them. The route secret, the route URLs that carry it, and JetStream replication cross the overlay network as plain `TCP`. WireGuard encrypts the link between hosts, but `security-007` needs verified encryption on every connection, and WireGuard doesn't verify the server on the connection itself.
- **Reason:** the lab has no certificate authority for the voters yet, and this change doesn't issue certificates or change the servers.
- **Undo:** issue a server certificate to each voter, add a `tls` block to the client and cluster sections of `nats.conf.j2`, apply the role one host at a time, and then delete this entry.

### The voter outside the container sandbox

- **Covers:** `nats.service.j2`. The voter runs straight on the host as the `nats` account. The unit sets only `NoNewPrivileges`, `ProtectSystem=strict`, and `ReadWritePaths`. Nothing isolates its network, its process list, or the rest of the filesystem, so a flaw in the server reaches the host.
- **Reason:** the design runs the voter as a host service, so that lame duck restarts and `systemd` limits apply to the process itself.
- **Undo:** run the server in a container with dropped capabilities and a read-only root, or add the remaining `systemd` sandbox settings to the unit, and then delete this entry.

### The loopback monitoring port

- **Covers:** the monitoring port `nats_monitor_port` (`8222`), started with `-m` in `nats.service.j2` and read by the health check in `tasks/restart.yml`. The port serves plain `HTTP` with no authentication, so any local process can read server, connection, and JetStream state.
- **Reason:** the restart health check needs the endpoint, and the monitor has no login of its own.
- **Undo:** put the monitor behind an authenticated listener or a Unix socket, point the health check at it, and then delete this entry.

### The object store grant for every lab node

- **Covers:** the account JWTs in `nats_accounts`. Every lab node's credential can read and write the object store, so one compromised node reaches the objects of all the others.
- **Reason:** the grant is one account for all lab nodes, because per-node accounts need a key ceremony that hasn't happened.
- **Undo:** issue a user per node with the object store subjects limited to that node's own bucket, replace the account JWTs in `nats_accounts`, and then delete this entry.
