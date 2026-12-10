---
type: Architecture Overview
title: Building block view
description: The events module packages, their roles, and their import relationships.
tags: [architecture, events]
status: stable
---

# 5. Building block view

<!-- cspell:words httpin -->

The `Containers` view locates the events Go module. The `Components` view traces Go imports through the command and health packages and through the standalone webhook packages. [Events workspace](workspace.dsl)

| Package | Responsibility |
| --- | --- |
| `cmd/tbhbdev-events`, `internal/cli` | Bind process arguments, signals, and I/O to command dispatch and exit codes. |
| `internal/cmd/serve`, `internal/cmd/healthcheck`, `internal/cmd/version` | Start the server, perform a liveness probe, or print the version. |
| `internal/adapters/httpserver` | Serve health routes, probe liveness, and drain the HTTP server. |
| `internal/domain/health` | Hold the concurrent readiness flag. |
| `internal/adapters/httpin` | Enforce the webhook route, body limit, and authentication. Translate intake outcomes to HTTP statuses. |
| `internal/domain/intake` | Normalize GitHub deliveries into envelopes and define the store contract. |
| `envelope` | Share event encoding, naming, and identity rules with other Go modules. |

The [Go architecture check](../../../events/.go-arch-lint.yml) enforces the package boundaries.
