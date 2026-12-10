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
| Choose plaintext or Transport Layer Security (TLS) | `setTLS` leaves the options untouched when you set no TLS flag. A client certificate needs both `-tls-cert` and `-tls-key`. |
| Stop cleanly | The process context ends on `SIGINT` or `SIGTERM`. The worker then stops its poller and logs the stop. |
| Fail fast on a bad address | The dial has a 5 second system info timeout. An unreachable Temporal ends the run with an error that includes the address. |
| Log for machines | The worker logs JSON with `log/slog` to standard error. |

The connection code stays apart from the workflow code, so a later change can add a workflow without touching `run`. The [building block view](05-building-block-view.md) lists the parts.
