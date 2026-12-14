---
type: Architecture Overview
title: 11. Risks and technical debt
description: The proxy integration gap.
tags: [architecture, api]
status: stable
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# 11. Risks and technical debt

The Traefik configuration sends requests under `/api` to port `8000` with the full path intact. The API defaults to port `8080`, and the generated router matches paths without that prefix.

The API tests exercise the listener directly. A deployment that exposes these routes through Traefik needs to align the port and path and verify the routes through the proxy.

[Proxy configuration](../../../ops/apps/traefik/render.py) · [API Compose manifest](../../../ops/apps/api/compose.yaml) · [Generated router](../../../factory/api/internal/gen/api.gen.go)
