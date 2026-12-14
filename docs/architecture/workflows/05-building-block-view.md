---
type: Architecture Overview
title: Building block view
description: The worker container, its components, and what each one does.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 5. Building block view

## Level 1: containers

The view `Containers` in [workspace.dsl](workspace.dsl) shows the workflow worker polling the Temporal server.

| Container | Responsibility |
| --- | --- |
| Workflow worker | The `serve` command of the Go binary `tbhbdev-workflows`. It polls one task queue and runs the registered workflows and Temporal activities. |
| Temporal | An external server. It stores Temporal workflow histories and dispatches tasks. |

## Level 2: the worker

The view `Components` shows the parts below and the calls between them.

| Component | Code | Responsibility |
| --- | --- | --- |
| Run loop | `Run` and `poll` in `internal/cmd/serve/serve.go` | Serves HTTP and dials Temporal. It starts the poller and drains both on a signal. |
| Security settings | `setTLS` in the same file | Builds the Transport Layer Security (TLS) configuration from the four TLS flags. |
| HTTP handler | `Handler` in the same file | Answers `GET /healthz` and `GET /version`. |
| Registry | `Register` in the same file | Registers the workflows and Temporal activities. It registers nothing yet. |

All four share the Go package `internal/cmd/serve`. The architecture check in `.go-arch-lint.yml` sees them as one `leaf` component, which `internal/cli` wires to the flags.

## Relationships

The run loop calls the security settings and serves the handler. It calls the registry before it starts the poller.
