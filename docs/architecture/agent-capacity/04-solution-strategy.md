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

Wiring, domain, and adapters make up the code today, and a fourth layer for command leaves (`internal/cmd`) arrives with the command table. Edges run from wiring to adapters and domain, and from adapters to domain. A reverse edge fails the check.

| Layer | Packages | Holds |
| --- | --- | --- |
| Wiring | `cmd/agent-capacity`, `internal/cli` | The process entry point, the commands, and the settings they read. |
| Domain | `internal/capacity`, `internal/domain/probe`, `internal/spool` | The quota window model and its aging rules, the quota probe policy, and the format of quota snapshots in the spool. |
| Adapters | `internal/source/claude`, `internal/source/agy`, `internal/source/codex`, `internal/session`, `internal/export` | The readers of each vendor's files, the session runner, and the metrics exporter. |

Adding an edge means changing `.go-arch-lint.yml`, so a reviewer sees that change beside the code that needs it.

Packages haven't yet moved into the layer folders that the Go boundaries standard names (`internal/cmd`, `internal/domain`, `internal/adapters`). `internal/capacity`, `internal/spool`, `internal/session`, `internal/export`, and `internal/source/*` keep their directories until later moves, and the contract treats each as its own architecture component. When one moves, only the `in:` path of its architecture component changes.
