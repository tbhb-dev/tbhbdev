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

Bazel builds the worker as part of one binary with `bazelisk build //factory/workflows/cmd/tbhbdev-workflows`. Compose publishes the listener of the image `//factory/workflows/container:image_multiarch` on `127.0.0.1:8080`, and the deploy agent checks `http://127.0.0.1:8080/version`.

Network access to the Temporal frontend is a must. Turning on Transport Layer Security (TLS) adds read access to the certificate files. `--address` defaults to `localhost:7233`, `--namespace` to `default`, and the task queue is always `factory`.
