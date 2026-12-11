---
type: Readme
title: The events deploy role
description: Run the events service image by digest with Compose, and record the security debt of its Tailscale listener.
tags: [ansible, events]
status: draft
---

This role pulls the events image by digest and runs it with Compose as user 65532. Its root is read-only, it drops every capability, it mounts no data volume, and its journal tag is `tbhbdev-events`. Read the logs with `journalctl -t tbhbdev-events`. Run `ansible/playbooks/tbhbdev-events.yml` against the `tbhbdev_events` inventory group.

A fresh deploy runs the health check alone. The NATS connection, the tunnel route, and the Tailscale listener stay off until the inventory sets their variables: `tbhbdev_events_nats_url` with `tbhbdev_events_nats_jwt` and `tbhbdev_events_nats_seed`, `tbhbdev_events_tunnel_image` with `tbhbdev_events_tunnel_token_file`, and `tbhbdev_events_tailscale_bind`. Compose mounts the tunnel token file read-only from a host path. Once on, the Tailscale listener serves the `grafana` and `tbhb` routes and none other.

`TBHBDEV_EVENTS_NATS_URL` holds the NATS address. `TBHBDEV_EVENTS_NATS_JWT` holds the user token (a JSON Web Token) and `TBHBDEV_EVENTS_NATS_SEED` the key seed, the two values that the service reads in place of a `.creds` file. Setting one of the three variables without the others fails the deploy, and the Compose task hides its output once the inventory sets all three.

## Security debt

### Plain HTTP on the Tailscale listener

**Covers:** the listener published on `tbhbdev_events_tailscale_bind`. It speaks plain HTTP, so requests cross the overlay network without verified encryption, which the security standard needs on every connection.

**Reason:** the service has no certificate yet, and issuing one is a separate change. WireGuard encrypts the link between hosts until then.

**Undo:** serve Transport Layer Security (TLS) on the listener, then remove this entry.
