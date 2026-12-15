---
type: Architecture Overview
title: Runtime view
description: How serve, the status-line hook, and quota probe move a reading from an agent to a metric.
tags: [architecture, go, agent-capacity]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-11T00:00:00Z"
---

# 6. Runtime view

## Capture with the status-line hook

1. Claude Code starts `agent-capacity statusline` and pipes its JSON to standard input.
2. `internal/cli` reads the `rate_limits` object and asks `spool` to store it as `claude-<alias>.json`.
3. The command logs a failure and exits 0, as the hook protocol requires.

## Quota probe

1. `probe` runs the vendor command as the account's user, with a timeout.
2. It keeps only the quota data, and `spool` writes it to the vendor's quota snapshot file. A failed quota probe keeps the previous file.

## Serve

1. `serve` builds a quota source registry from its flags and reads each quota source every `--interval`.
2. `capacity` ages each reading into `fresh`, `carried`, or `reset` and `export` records the gauges.
3. The OpenTelemetry SDK exports them on its own interval. An interrupt or termination signal flushes pending metrics and shuts the exporters down within a bounded time.
