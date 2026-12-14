---
type: Architecture Overview
title: 3. Context and scope
description: The service boundary and interfaces.
tags: [architecture, api]
status: stable
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# 3. Context and scope

The `SystemContext` view shows the Contributor inherited from the factory workspace and the HTTP clients that call the API.

| Interface | Purpose |
| --- | --- |
| `GET /v1/version` | Return the build version as JSON. |
| `GET /healthz` | Report liveness with HTTP 200. |
| `GET /readyz` | Report readiness with HTTP 200 or 503. |
| `tbhbdev-api serve`, `healthcheck`, and `version` | Start the listener, probe liveness, or print the build version. |

[Structurizr workspace](workspace.dsl) · [OpenAPI contract](../../../factory/api/openapi/api.yaml) · [Command wiring](../../../factory/api/internal/cli/cli.go)
