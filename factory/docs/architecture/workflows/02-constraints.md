---
type: Architecture Overview
title: Constraints
description: The module, check, and runtime limits that shape the workflows worker.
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
| The worker is its own Go module. | `factory/workflow-worker/go.mod` | It depends on the Temporal Go SDK and on no other `factory` module. |
| Only the `cmd` component exists. | `.go-arch-lint.yml` | The architecture check allows `cmd` packages to import each other and to use the Temporal and `testify` packages. Any other vendor is refused. |
| Flags are the only configuration. | `cmd/tbhbdev-workflow-worker/main.go` | The worker reads no environment variable and no file, except the certificate files that the TLS flags name. |
| The minimum TLS version is 1.2. | `setTLS` in `main.go` | A TLS flag turns on TLS 1.2 or later. Without a TLS flag the connection is plaintext. |
| Factory code can't depend on products. | [Factory architecture](01-introduction-and-goals.md#users) | The worker imports nothing from `lib/`. |

The Bazel checks for the module are in [BUILD.bazel](../../../workflow-worker/BUILD.bazel): lint, architecture, dead code, vulnerability, and module tidiness.
