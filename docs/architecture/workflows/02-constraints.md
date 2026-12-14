---
type: Architecture Overview
title: Constraints
description: The module, check, and runtime limits that bound the workflows worker.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 2. Constraints

| Constraint | Source | Effect |
| --- | --- | --- |
| The service is its own Go module. | `factory/workflows/go.mod` | It depends on the Temporal Go SDK, `cobra`, and `factory/support`, and on no other `factory` module. |
| Leaves import nothing in the module. | `.go-arch-lint.yml` | Wiring packages (`cmd`, `internal/cli`) import the command leaves. A leaf such as `internal/cmd/serve` uses only `support` and the Temporal SDK. |
| The listen address comes from a flag or the environment. | `internal/cli/cli.go` | `--listen` or `TBHBDEV_WORKFLOWS_LISTEN` sets it, with `:8080` as the default. The Temporal settings are flags. |
| Transport Layer Security (TLS) 1.2 is the oldest version. | `setTLS` in `internal/cmd/serve/serve.go` | A TLS flag turns on TLS 1.2 or later. Without a TLS flag the connection is plaintext. |
| Factory code can't depend on products. | [Factory architecture](../../../factory/docs/architecture/factory/01-introduction-and-goals.md) | The service doesn't import `lib/`. |

The module BUILD file in [factory/workflows](../../../factory/workflows/BUILD.bazel) sets up the lint, architecture, dead code, vulnerability, and module tidiness checks.
