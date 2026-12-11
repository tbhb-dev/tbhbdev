---
type: Readme
title: The dispatcher deploy role
description: Run the dispatcher image by digest with Compose, with its credentials off by default.
tags: [ansible, dispatcher]
status: draft
---

This role pulls the dispatcher image by digest and runs it with Compose as user 65532. Its root is read-only, it drops every capability, it mounts no data volume, it doesn't publish a port, and its journal tag is `tbhbdev-dispatcher`. Read the logs with `journalctl -t tbhbdev-dispatcher`. Run `ansible/playbooks/tbhbdev-dispatcher.yml` against the `tbhbdev_dispatcher` inventory group.

A fresh deploy runs the health check alone. The NATS credentials file and the Temporal client certificate stay off until the inventory sets `tbhbdev_dispatcher_nats_creds_file`, or `tbhbdev_dispatcher_temporal_cert_file` together with `tbhbdev_dispatcher_temporal_key_file`. Compose mounts each secret file read-only from a host path.
