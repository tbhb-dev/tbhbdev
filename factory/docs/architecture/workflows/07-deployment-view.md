---
type: Architecture Overview
title: Deployment view
description: Where the worker runs, as far as the repository records.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 7. Deployment view

Bazel builds the worker as part of one binary with `bazelisk build //factory/workflows/cmd/tbhbdev-workflows`. The image target is `//factory/workflows/container:image_multiarch`. Compose publishes the listener on `127.0.0.1:8080`, and the deploy agent checks `http://127.0.0.1:8080/version`.

The worker needs network access to the Temporal frontend. With Transport Layer Security (TLS) on, it also needs read access to the certificate files.

The defaults are `localhost:7233` for `--address` and the namespace `default`. The task queue is always `factory`.
