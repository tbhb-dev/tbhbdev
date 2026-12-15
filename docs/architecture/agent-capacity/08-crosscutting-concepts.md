---
type: Architecture Overview
title: Cross-cutting concepts
description: Settings, logging, secrets, and exit codes across the agent-capacity packages.
tags: [architecture, go, agent-capacity]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-11T00:00:00Z"
---

# 8. Cross-cutting concepts

- **Settings.** `internal/cli` reads flags and environment variables once at startup, and a bad value stops the command with the name of the setting.
- **Logging.** Commands write JSON logs to standard error. `serve` and the session runner also send logs to the collector. The Claude quota source never logs line content.
- **Secrets.** The service doesn't read a secret, and the image doesn't contain a token or a sign-in directory, so `go-service-009` has little to apply to. The exception is the optional headers of the OpenTelemetry Protocol (OTLP) exporter, which the exporter reads from `OTEL_EXPORTER_OTLP_HEADERS` (see section 11).
- **Exit codes.** A command returns its exit code to `cmd/agent-capacity`, which passes it to `os.Exit`. `statusline` returns 0 in every case.
- **Files.** Spool and quota probe writes are atomic, and a separate file per vendor and account keeps one invalid quota snapshot from blocking the rest.
