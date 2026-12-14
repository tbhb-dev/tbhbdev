---
type: Architecture Overview
title: Deployment view
description: The container image and the mounts agent-capacity needs at runtime.
tags: [architecture, go, agent-capacity]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-11T00:00:00Z"
---

# 7. Deployment view

Bazel builds one static binary with `cgo` off, and the image is a distroless static base that runs `agent-capacity serve` as user `65532:65532`. The `ci` workflow builds the image for Linux amd64 and arm64 on every pull request.

| Mount or setting | Purpose |
| --- | --- |
| `/spool`, read-only | The quota snapshots that the hooks and quota probes write on the host. |
| `/codex/sessions`, read-only | The Codex rollout files. |
| `OTEL_EXPORTER_OTLP_*` | The collector destination, protocol, and headers. |

The repository doesn't record which host runs the image. Each host's operator chooses the runtime user, which must own the spool, and the timers that run `probe`.
