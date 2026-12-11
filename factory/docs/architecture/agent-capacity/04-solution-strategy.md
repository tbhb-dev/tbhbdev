---
type: Architecture Overview
title: Solution strategy
description: How the code separates policy from the readers and exporters, and why the contract is deny by default.
tags: [architecture, go, agent-capacity]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-11T00:00:00Z"
---

# 4. Solution strategy

The code has four layers, and an edge may only point from wiring toward adapters or domain, and from adapters toward domain.

| Layer | Packages | Holds |
| --- | --- | --- |
| Wiring | `cmd/agent-capacity`, `internal/cli` | The process entry point, the commands, and the settings they read. |
| Domain | `internal/capacity`, `internal/domain/probe`, `internal/spool` | The window model and its aging rules, the probe policy, and the spool snapshot format. |
| Adapters | `internal/source/claude`, `internal/source/agy`, `internal/source/codex`, `internal/session`, `internal/export` | The readers of each vendor's files, the session runner, and the OTLP exporter. |

The contract lists each allowed edge and refuses the rest. A new edge needs a change to `.go-arch-lint.yml`, and a reviewer sees that change beside the code that needs it.

The module has not yet split into the layer folders that the Go boundaries standard names (`internal/cmd`, `internal/domain`, `internal/adapters`). `internal/capacity`, `internal/spool`, `internal/session`, `internal/export`, and `internal/source/*` keep their directories until later moves, and the contract treats each as its own component, so it needs no change when they move except the `in:` path.
