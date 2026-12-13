---
type: Architecture Overview
title: Runtime view
description: How the worker starts, runs, and stops.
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

1. `internal/cli` parses the flags and passes the options to `Run`.
2. `Run` listens on `--listen` and serves HTTP. `/healthz` answers 503.
3. With a deployment name or build ID, `poll` runs `setTLS`, which refuses a certificate without a key, or a key without a certificate.
4. `poll` dials Temporal, retrying a failed dial. A dial that runs out of attempts returns an error with the address in its text.
5. `poll` registers the workflows and activities, starts the poller on the `factory` task queue, and marks the worker as running. `/healthz` then answers 200.

## Stop

On a signal the context ends. The worker stops its poller within 20 seconds, `/healthz` answers 503, and the HTTP server drains. `TestServeRunsTheWorkerThenDrainsOnSIGTERM` starts a development server and checks this end to end.
