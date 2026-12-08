---
type: Standard
id: go-observability
practice: software-development
title: Go observability standard
description: Rules for logs, traces, and metrics in Go services and commands, including the log export to Loki.
status: active
owner: tools
updated: "2026-12-08"
---

# Go observability standard

<!-- cspell:words otelslog logr -->

## Purpose

Use this standard to write Go logs, traces, and metrics that correlate and that never hold up or break the program.
Each rule covers `log/slog`, the OpenTelemetry Go SDK, or middleware. Each service sends its logs to Loki through the collector.

## Scope

This standard applies to Go services and command-line tools in this repository that emit logs, traces, or metrics.
Field names, cardinality limits, and destinations belong to the language-neutral observability standard. This page doesn't repeat them.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `go-observability-001` | `must` | Log through an injected `*slog.Logger` and pass the active `context.Context` with `LogAttrs` or the `*Context` methods. | Context lets the handler add the trace and span IDs to the record. | Pull request review |
| `go-observability-002` | `must` | Build the logger on the `otelslog` bridge and export logs with `OTLP` to the collector that routes them to Loki. | Each service sends logs to Loki the same way, and a log line links to its trace. | Pull request review |
| `go-observability-003` | `must` | Never log `argv`, configuration values, credentials, file paths, request bodies, or signatures. Cap and sanitize each request-supplied value you do log. | A sender can't leak a secret or forge a log line. | Pull request review |
| `go-observability-004` | `must` | Take the log handler, `TracerProvider`, and `MeterProvider` from the caller. Don't read the environment or set a global provider outside `main`. Fall back to a no-op provider when one is nil. | Tests and libraries don't depend on ambient state, and a missing collector doesn't cost the program anything. | Pull request review |
| `go-observability-005` | `must` | Give each span a fixed name, such as the command path or route pattern, and set a bounded error class on failure. | A span name from user input floods the trace backend with unique names. | Pull request review |
| `go-observability-006` | `must` | Extract the W3C parent context in the boundary middleware and start a child span for a valid parent. | A request or command joins the trace of its caller. | Pull request review |
| `go-observability-007` | `must` | Record each request in one middleware. It starts the span and logs one completion line while the span is active. It also records the status and the duration. | One middleware writes every signal for a request, so a handler can't omit them. | Pull request review |
| `go-observability-008` | `must` | Create each metric instrument once at construction with a constant name. Take attribute values from a fixed set. | A per-call instrument or an open-ended value grows memory and series without bound. | Pull request review |
| `go-observability-009` | `must` | End the span before flushing, flush logs, traces, and metrics under one shutdown deadline with retries off, discard output from the SDK logger and error handler, and keep the exit status when an export fails. | A slow or absent collector can't delay or change the result of the work. | Pull request review and each service's test against a receiver fixture |

**Retired IDs (never reused)**: none.

## How it's checked

Reviewers check each rule against the changed files.
For a service or command, use an in-memory recorder and a local `OTLP` receiver fixture to assert one completion log and one span. Check that their trace and span IDs match, that the span has the inherited parent, and that it carries allowed attributes alone. Assert them on the wire record, not on the SDK object.
Test a collector that's off, denied, absent, and stalled. Before release, follow one log line in Loki to its trace.

## Exceptions

A `must` rule requires compliance unless an applicable exception allows a departure.

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Go boundaries standard](go-boundaries.md)
- [Go testing standard](go-testing.md)
- [Telemetry and startup design](../../factory/docs/designs/go-cli-bootstrap/F-telemetry-and-startup.md)
