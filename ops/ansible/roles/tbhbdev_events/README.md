---
type: Readme
title: The events deploy role
description: Run the events service image by digest with Compose, and record the security debt of its Tailscale listener.
tags: [ansible, events]
status: draft
---

This role pulls the events image by digest and runs it with Compose as user 65532. Its root is read-only, it drops every capability, it mounts no data volume, and its journal tag is `tbhbdev-events`. Read the logs with `journalctl -t tbhbdev-events`. Run `ansible/playbooks/tbhbdev-events.yml` against the `tbhbdev_events` inventory group.

A fresh deploy runs the health check alone. The tunnel route and the Tailscale listener stay off until the inventory sets `tbhbdev_events_tunnel_image` with `tbhbdev_events_tunnel_token_file`, and `tbhbdev_events_tailscale_bind`. Compose mounts the tunnel token file read-only from a host path. Once on, the Tailscale listener serves the `grafana` and `tbhb` routes and none other.

## Intake and archive

Set `tbhbdev_events_nats_url` to the NATS server URL without credentials to start intake and archiving. Set `tbhbdev_events_repositories` to a list of repository patterns to filter intake. An empty list accepts all repositories.

Intake requires two absolute paths on the deploy host.

- `tbhbdev_events_secrets_env_file` points to a Compose environment file with one unquoted assignment per line for `TBHBDEV_EVENTS_NATS_JWT`, `TBHBDEV_EVENTS_NATS_SEED`, and `TBHBDEV_EVENTS_GITHUB_SECRET`. Compose reads the values literally.
- `tbhbdev_events_database_url_file` points to a file containing the database connection URL. It must be readable by container user 65532. Compose mounts it read-only and sets `TBHBDEV_EVENTS_DATABASE_URL_FILE` to its path in the container.

## Security debt

### Plain HTTP on the Tailscale listener

**Covers:** the listener published on `tbhbdev_events_tailscale_bind`. It speaks plain HTTP, so requests cross the overlay network without verified encryption, which the security standard needs on every connection.

**Reason:** the service has no certificate yet, and issuing one is a separate change. WireGuard encrypts the link between hosts until then.

**Undo:** serve Transport Layer Security (TLS) on the listener, then remove this entry.
