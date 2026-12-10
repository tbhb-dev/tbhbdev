---
type: Architecture Overview
title: Context and scope
description: Callers and interfaces of the running service and its reusable packages.
tags: [architecture, events]
status: stable
---

# 3. Context and scope

The `Context` view shows the contributor who runs the service through its command line and HTTP probes. It reuses the `Contributor` from the [factory workspace](../factory/workspace.dsl). [Events workspace](workspace.dsl)

| Caller | Interface | Boundary |
| --- | --- | --- |
| Operator | `serve`, `healthcheck`, `version` | Run `tbhbdev-events serve` to start the server. The other commands report liveness and the build version, respectively. |
| Container health check | `GET /healthz` | HTTP 200 reports that the server can answer a request. |
| Readiness client | `GET /readyz` | HTTP 200 reports readiness. HTTP 503 reports a server that has yet to become ready or has begun draining. |
| GitHub | `POST /webhooks/github` | The standalone handler accepts signed deliveries. |
| Go module | `envelope` | Callers encode events with the shared format. They use the subject for routing and the delivery key to identify retries. The package also computes a body hash. |
