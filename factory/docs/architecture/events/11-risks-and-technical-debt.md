---
type: Architecture Overview
title: Risks and technical debt
description: Where the current service stops short of durable end-to-end event delivery.
tags: [architecture, events]
status: stable
---

# 11. Risks and technical debt

- In Compose, `serve` answers `/healthz` and `/readyz`. To accept live GitHub deliveries, the process needs a route for the handler and a store. [Runtime view](06-runtime-view.md)
- Handler tests supply store results to check the HTTP responses. When maintainers add a store, they need to test persistence and how retries behave across a process restart. [Handler tests](../../../events/internal/adapters/httpin/httpin_internal_test.go)
- Compose probes liveness by checking for a reply from `/healthz`. For deployments that accept events, delivery health also depends on whether the store can accept writes. [Deployment view](07-deployment-view.md)
