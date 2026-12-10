---
type: Architecture Overview
title: Cross-cutting concepts
description: Logging, errors, and connection security in the workflows worker.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 8. Cross-cutting concepts

## Logging

The worker writes JSON logs with `log/slog` to standard error. It logs the start and stop, and any failure that ends the run. It doesn't print flag parsing errors, because they can quote argument values.

## Errors

Each error wraps its cause with `%w` and says which step failed: reading the CA, loading the key pair, dialing, or starting the worker. The usage error is a sentinel, `errUsage`, so tests can match it.

## Connection security

Transport Layer Security (TLS) is opt-in. A CA file sets the root certificates. A certificate and key pair gives mutual TLS. A server name sets the name to verify. TLS 1.2 is the oldest version the worker accepts.

## Testing

The tests use a Temporal development server and generated certificates. They run the workflow end to end. They also cover the usage errors, the dial failure, and each TLS case.
