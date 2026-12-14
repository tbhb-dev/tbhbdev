---
type: Architecture Overview
title: 2. Constraints
description: Rules for the contract, Go imports, and startup.
tags: [architecture, api]
status: stable
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# 2. Constraints

| Constraint | Effect |
| --- | --- |
| OpenAPI 3.0.3 | Change the spec first, then generate the Go code. |
| Go imports | The entry point calls the command package. From there, the serve path goes to the HTTP adapter and then to the router. |
| Startup | A free port and valid settings are enough to start the server. |

The routes serve build and health data from the process. The server can run with the built-in settings, so a config file is optional.

[OpenAPI contract](../../../factory/api/openapi/api.yaml) · [Go import rules](../../../factory/api/.go-arch-lint.yml) · [Listener](../../../factory/api/internal/adapters/httpin/httpin.go)
