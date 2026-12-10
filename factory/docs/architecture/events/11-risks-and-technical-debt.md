---
type: Architecture Overview
title: Risks and technical debt
description: Where the current service stops short of durable end-to-end event delivery.
tags: [architecture, events]
status: stable
---

# 11. Risks and technical debt

- The deployed command serves health only. Wiring the GitHub handler into the process will need a listener and a store implementation before a live delivery can exercise the same path as the handler tests. [Runtime view](06-runtime-view.md)
- The handler tests supply the store outcomes. They prove how HTTP responses map to store results. Durable persistence and retry deduplication still need coverage when a store is wired in. [Handler tests](../../../events/internal/adapters/httpin/httpin_internal_test.go)
- Compose probes liveness. A healthy container therefore shows that the HTTP process responds. Delivery health will need its own signal when the deployed process accepts events. [Deployment view](07-deployment-view.md)
