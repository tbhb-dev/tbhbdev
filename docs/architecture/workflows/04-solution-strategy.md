---
type: Architecture Overview
title: Solution strategy
description: The choices that guide the workflows worker.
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
| Run workflows on one queue | One `worker.New` poller on the `factory` task queue. The SDK registers each function under its own name. |
| Choose plaintext or Transport Layer Security (TLS) | `setTLS` leaves the options untouched when every TLS flag is empty. A client certificate needs both `--tls-cert` and `--tls-key`. |
| Report readiness | `/healthz` answers 503 until the poller starts and again after it stops. |
| Wait for a late Temporal | The dial retries 10 times, 2 seconds apart. A signal during the retries ends the run cleanly. |
| Roll out versions | The worker runs under a Temporal worker deployment version, and new runs auto-upgrade to it. |
| Serve without Temporal | Without a deployment name and a build ID, the service answers HTTP only. A break-glass deploy runs this way while Temporal is down. |
| Stop cleanly | The process context ends on a signal. The worker stops its poller and the HTTP server drains within 20 seconds. |

The connection code stays apart from the registrations, so a later change can add a Temporal workflow without touching `Run`. The [building block view](05-building-block-view.md) lists the parts.
