---
type: Architecture Overview
title: Runtime view
description: How the worker starts, runs the ping workflow, and stops.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 6. Runtime view

## Start

1. `run` parses the flags. An unknown flag or a positional argument returns the usage error.
2. `setTLS` builds the Transport Layer Security (TLS) configuration. It returns the usage error for a certificate without a key, or a key without a certificate.
3. The worker dials Temporal. A failed dial returns an error with the address in its text.
4. The worker registers `ping` and `echo` and starts polling. It then logs `workflow worker started` with the address, namespace, and task queue.

## Run the ping workflow

1. A client starts `ping` on the task queue with a string input.
2. The worker runs `ping`, which schedules the `echo` activity.
3. The worker runs `echo`, and the workflow returns its output to the client.

If the activity fails or exceeds its 10 second timeout, `ping` returns an error that wraps the failure.

## Stop

On `SIGINT` or `SIGTERM` the context ends, the worker stops its poller, and the process logs `workflow worker stopped`. The tests in `main_internal_test.go` start a development server and run `ping` end to end.
