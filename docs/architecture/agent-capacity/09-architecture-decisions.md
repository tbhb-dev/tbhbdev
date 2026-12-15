---
type: Architecture Overview
title: Architecture decisions
description: Why the import contract lists each edge and limits vendors to the wiring and adapter layers.
tags: [architecture, go, agent-capacity]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-11T00:00:00Z"
---

# 9. Architecture decisions

## The contract lists every edge

`.go-arch-lint.yml` allows `cmd` only the `cli` architecture component and no vendor. The earlier contract let `cmd` use every architecture component and the telemetry vendors, which made the entry point a second app layer. Now an import from `cmd` to anything but `cli` fails `go_arch_lint_test`.

- **Consequence.** A new package needs its own architecture component and its own list before another package can import it.
- **Alternative rejected.** Grouping the adapters under one architecture component would shorten the file, but it would let one adapter import another.

## Packages move later

The contract maps today's directories onto the layers instead of waiting for the move to `internal/domain` and `internal/adapters`. When a package moves, only its `in:` path changes.

The decision record is [List every import edge](decisions/0001-list-every-import-edge.md).
