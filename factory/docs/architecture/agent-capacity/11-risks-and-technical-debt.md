---
type: Architecture Overview
title: Risks and technical debt
description: The known gaps between agent-capacity and the Go standards, and what closes each.
tags: [architecture, go, agent-capacity]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-11T00:00:00Z"
---

# 11. Risks and technical debt

| Item | Effect | Closes when |
| --- | --- | --- |
| `capacity`, `spool`, `session`, `export`, and `source/*` sit outside the layer folders. | The directory names don't show the layer. | The packages move under `internal/domain` and `internal/adapters`. |
| `internal/cli` imports the OpenTelemetry API and contrib bridges. | Wiring depends on a telemetry vendor. | The telemetry setup moves into an adapter. |
| `export` and `cli` read `OTEL_EXPORTER_OTLP_*` directly, including the optional headers. | A header can hold a credential in the process environment, which `go-service-009` advises against. | The settings read moves to wiring as typed options, and a header comes from a file. |
| `session`, `probe`, and the Codex probe call `os/exec` directly. | Process code sits outside a subprocess adapter. | The process adapter takes over those calls. |
| The collector has no health or readiness signal. | The orchestrator can't tell a stuck collector from a healthy one. | A `/healthz` and a readiness check land with the command table. |
