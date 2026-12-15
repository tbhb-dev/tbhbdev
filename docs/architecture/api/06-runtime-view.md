---
type: Architecture Overview
title: 6. Runtime view
description: Startup, requests, probes, and shutdown.
tags: [architecture, api]
status: stable
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# 6. Runtime view

1. Start with `serve`, which resolves the listen address and binds the TCP listener. A bind failure ends the command with an error.
2. For each request, the router calls the typed operation. Version returns the binary version and service liveness returns HTTP 200. Service readiness checks the request context, which inherits cancellation from the service.
3. Run `healthcheck` in a separate process to send `GET /healthz`. For a wildcard listener, it uses loopback. It requires HTTP 200 within five seconds.
4. On `SIGINT` or `SIGTERM`, the process cancels the service context. Service readiness then returns false. Shutdown stops new connections and gives active requests up to five seconds to drain.

[Signal setup](../../../factory/api/cmd/tbhbdev-api/main.go) · [Server lifecycle](../../../factory/api/internal/adapters/httpin/httpin.go) · [Probe adapter](../../../factory/api/internal/adapters/healthprobe/healthprobe.go)
