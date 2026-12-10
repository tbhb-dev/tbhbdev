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

The worker writes JSON logs with `log/slog` to standard error. It logs the start and stop, and any failure that ends the run. Flag parsing errors aren't printed, because they can quote argument values.

## Errors

Each error wraps its cause with `%w` and names the step: reading the CA, loading the key pair, dialing, or starting the worker. The usage error is a sentinel, `errUsage`, so tests can match it.

## Connection security

TLS is opt-in. A CA file sets the root certificates. A certificate and key pair gives mutual TLS. A server name sets the name to verify. The minimum version is TLS 1.2.

## Testing

The tests use a Temporal development server and generated certificates. They cover the workflow end to end, the usage errors, the dial failure, and each TLS case.
