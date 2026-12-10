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
| Workflow worker | The Go binary `tbhbdev-workflow-worker`. It polls one task queue and runs the registered workflows and activities. |
| Temporal | An external server. It stores workflow histories and dispatches tasks. |

## Level 2: the worker

The view `Components` shows the parts below and the calls between them.

| Component | Code | Responsibility |
| --- | --- | --- |
| Run loop | `run` in `cmd/tbhbdev-workflow-worker/main.go` | Parses the flags, dials Temporal, registers `ping` and `echo`, and polls until the context ends. |
| Security settings | `setTLS` in the same file | Builds the Transport Layer Security (TLS) configuration from the four TLS flags. |
| ping workflow | `ping` in the same file | Runs the `echo` activity with a start-to-close timeout of 10 seconds and returns its output. |
| echo activity | `echo` in the same file | Returns its input. |

All four share the Go package `cmd/tbhbdev-workflow-worker`. The architecture check in `.go-arch-lint.yml` sees them as the `cmd` component.

## Relationships

The run loop calls the security settings and registers the workflow and the activity. The workflow runs the activity through Temporal.
