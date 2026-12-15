---
type: Architecture Overview
title: Building block view
description: The packages of agent-capacity and the import edges the architecture check allows between them.
tags: [architecture, go, agent-capacity]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-11T00:00:00Z"
---

# 5. Building block view

<!-- cspell:words creack -->

Each row is one architecture component in `.go-arch-lint.yml`. A package may import the architecture components and vendors in its row, and itself.

| Architecture component | Directory | Layer | May import | May use |
| --- | --- | --- | --- | --- |
| `cmd` | `cmd/agent-capacity` | Wiring | `cli` | No vendor |
| `cli` | `internal/cli` | Wiring | `capacity`, `probe`, `export`, `codex`, `spool`, `claude`, `agy`, `session` | OpenTelemetry API and contrib bridges, `factory/support`, `factory/config`, testify |
| `capacity` | `internal/capacity` | Domain | None | testify |
| `probe` | `internal/domain/probe` | Domain | `capacity` | testify |
| `spool` | `internal/spool` | Domain | `capacity` | `factory/support/files`, testify |
| `claude` | `internal/source/claude` | Adapter | `spool`, `capacity` | testify |
| `agy` | `internal/source/agy` | Adapter | `spool`, `capacity` | testify |
| `codex` | `internal/source/codex` | Adapter | `spool`, `capacity` | testify |
| `session` | `internal/session` | Adapter | `spool`, `capacity` | `creack/pty`, `golang.org/x/sys` |
| `export` | `internal/export` | Adapter | `capacity` | OpenTelemetry SDK and exporters, protobuf, testify |

No domain package imports an adapter, and no adapter imports `cli`. `workspace.dsl` in this folder draws the same edges as a C4 component view.

`spool` sits in the domain row because it defines the quota snapshot format that every quota source reads and the quota probes write. Its `files` import is the shared atomic-write helper.
