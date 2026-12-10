---
type: Architecture Overview
title: Solution strategy
description: The choices that give the workflows worker its shape.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 4. Solution strategy

| Goal | Approach |
| --- | --- |
| Run workflows on one queue | One `worker.New` poller on the task queue from `-task-queue`. The SDK registers each function under its own name. |
| Choose plaintext or TLS | `setTLS` leaves the options untouched when no TLS flag is set. A client certificate needs both `-tls-cert` and `-tls-key`. |
| Stop cleanly | The process context ends on `SIGINT` or `SIGTERM`. The worker then stops its poller and logs the stop. |
| Fail fast on a bad address | The dial has a 5 second system info timeout, so an unreachable Temporal ends the run with an error that names the address. |
| Keep logs readable by machines | The worker logs JSON with `log/slog` to standard error. |

The behavior that lives in workflows is kept apart from the connection code, so that a later change can add a workflow without touching `run`. [Building block view](05-building-block-view.md) lists the parts.
