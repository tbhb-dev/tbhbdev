---
type: Design Appendix
title: Self-hosted Temporal server host-health worker
description: The sweep, the identity, and the certificate renewal path of the host-health worker.
tags: [temporal, workers, host-health, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Temporal server host-health worker

Back to [the design](README.md).

The host-health worker is one of the workflow workers that connect to the frontend. It checks that each host in a list is healthy and records the result. This appendix gives the rules. [D15](D-decisions.md#d15-how-does-the-host-health-worker-sweep-hosts), [D16](D-decisions.md#d16-which-identity-does-the-host-health-worker-use), and [D17](D-decisions.md#d17-how-does-the-host-health-worker-renew-its-certificate) record the decisions. A separate deployment-specifics document, kept outside this repository, gives the value of each placeholder.

## Sweep

A schedule in the `workflows` namespace starts one sweep workflow every `<sweep-interval>`. The sweep reads the host list from `<host-list-path>` and checks each host once, with one activity per host and a timeout of `<check-timeout>`. A host that fails or times out counts as unhealthy for that sweep, and the sweep goes on to the next host. The schedule skips a start while the previous sweep still runs, so sweeps never overlap.

The worker polls the `host-health` task queue ([D7](D-decisions.md#d7-which-namespaces-exist-and-who-creates-them)). When no worker polls it, the task backlog alert of [Appendix C](C-deployment.md#observability) fires.

## Identity

The worker connects to the frontend at `<frontend-service-name>` with its own client leaf from the internal certificate authority. The leaf names the identity `<host-health-identity>`, which no other client shares. The worker's host holds the key at `<certificate-directory>` with mode 0600. Mutual TLS is still the only access control ([D2](D-decisions.md#d2-is-mutual-transport-layer-security-the-only-access-control-on-the-frontend)), so this leaf has full rights in every namespace. A distinct identity lets ops revoke it alone and tell its requests apart in the server logs.

## Renewal path

Leaves last 72 hours by default. A systemd timer on the worker's host, named `<renewal-timer>`, runs the certificate authority's renew command every 24 hours and writes the new leaf to `<certificate-directory>`. The worker reloads the files without a restart. A failed renewal leaves the old leaf in place, and the existing alert at 24 hours of life left fires before the leaf expires.

## Not in this design

- Which checks run against each host. The host list and the checks belong to the worker's own code.
- Alert rules on the health results. The sweep records results and doesn't page.
