---
type: Architecture Overview
title: Context and scope
description: The agents, host files, and telemetry collector around agent-capacity.
tags: [architecture, go, agent-capacity]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-11T00:00:00Z"
---

# 3. Context and scope

## Context

- Claude Code pipes its status-line JSON to the `statusline` hook, and the hook stores the `rate_limits` object in the spool.
- `probe` runs `agy` or `codex app-server` as the account's user and stores the quota data it reports in the spool. The Claude probe stores `rate_limit_event` lines in an events file.
- `serve` reads the spool, the events file, and Codex rollout files, and exports gauges to an OpenTelemetry collector over OTLP. Operators set the destination with the `OTEL_EXPORTER_OTLP_*` variables.

## Scope

In scope: the reading, aging, and export of plan windows, and the commands that capture them. Out of scope: deciding what to do with capacity (the collector's consumers decide), and the agents' own authentication, which `agent-capacity` never reads. The image holds no token and no sign-in directory.
