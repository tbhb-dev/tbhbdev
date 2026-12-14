---
type: Architecture Overview
title: Cross-cutting concepts
description: Errors, connection security, and tests in the workflows worker.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 8. Cross-cutting concepts

## Errors

Each error wraps its cause with `%w` and says which step failed: listening, reading the CA, loading the key pair, dialing, starting the worker, serving, or draining.

## Connection security

Transport Layer Security (TLS) is opt-in. A CA file sets the root certificates. A certificate and key pair gives mutual TLS. A server name sets the name to verify. TLS 1.2 is the oldest version the worker accepts.

## Testing

The end-to-end test in `internal/e2e` starts a Temporal development server and runs `serve` against it. Tests in `internal/cmd/serve` cover the dial retries, the health handler, and a stop during the retries.
