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
| The worker is its own Go module. | `factory/workflow-worker/go.mod` | It depends on the Temporal Go SDK and on no other `factory` module. |
| Only the `cmd` component exists. | `.go-arch-lint.yml` | The architecture check lets `cmd` packages import each other and use the Temporal and `testify` packages. It refuses any other vendor. |
| Flags are the only configuration. | `cmd/tbhbdev-workflow-worker/main.go` | The worker doesn't read the environment or a file, except the certificate files that the Transport Layer Security (TLS) flags name. |
| TLS 1.2 is the oldest version. | `setTLS` in `main.go` | A TLS flag turns on TLS 1.2 or later. Without a TLS flag the connection is plaintext. |
| Factory code can't depend on products. | [Factory architecture](../factory/01-introduction-and-goals.md) | The worker doesn't import `lib/`. |

The module BUILD file in [factory/workflow-worker](../../../workflow-worker/BUILD.bazel) sets up the lint, architecture, dead code, vulnerability, and module tidiness checks.
