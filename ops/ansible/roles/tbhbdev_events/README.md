---
type: Readme
title: The events deploy role
description: Run the events service image by digest with Compose, and record the security debt of its Tailscale listener.
tags: [ansible, events]
status: draft
---

The `tbhbdev_events` role pulls the events image by digest and runs it with Compose as user 65532 with a read-only root, no capabilities, no data volume, and the journal tag `tbhbdev-events`. Read the logs with `journalctl -t tbhbdev-events`. The `ansible/playbooks/tbhbdev-events.yml` playbook targets the `tbhbdev_events` inventory group.

The skeleton deploys with its health check only. The NATS credentials file, the tunnel route, and the Tailscale listener are off until the inventory sets `tbhbdev_events_nats_creds_file`, `tbhbdev_events_tunnel_image` with `tbhbdev_events_tunnel_token_file`, and `tbhbdev_events_tailscale_bind`. The role mounts each secret file read-only from a host path and never reads it. The Tailscale listener serves only the `grafana` and `tbhb` routes.

## Security debt

### Plain HTTP on the Tailscale listener

**Covers:** the listener published on `tbhbdev_events_tailscale_bind`. It speaks plain HTTP, so requests cross the overlay network without verified encryption, which the security standard needs on every connection.

**Reason:** the service has no certificate yet, and issuing one is a separate change. WireGuard encrypts the link between hosts until then.

**Undo:** serve TLS on the listener, then remove this entry.
