---
type: Architecture Overview
title: 9. Architecture decisions
description: The choices behind the routes and server lifecycle.
tags: [architecture, api]
status: stable
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# 9. Architecture decisions

| Decision | Reason | Evidence |
| --- | --- | --- |
| Generate HTTP bindings from OpenAPI. | The contract defines operation signatures, routes, and response types for server and client generation. | [Decision record](decisions/0001-generate-http-bindings-from-openapi.md) |
| Keep service liveness and service readiness separate. | An operator can distinguish a process that answers HTTP from a listener that can take traffic. | [Go service standard](../../standards/go-service.md) |
| Keep listener lifecycle in the HTTP adapter. | The command passes a context and settings so the adapter can start and stop the listener. | [HTTP adapter](../../../factory/api/internal/adapters/httpin/httpin.go) |
