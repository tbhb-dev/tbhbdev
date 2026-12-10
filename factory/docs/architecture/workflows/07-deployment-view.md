---
type: Architecture Overview
title: Deployment view
description: What is known about where the worker runs.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 7. Deployment view

The worker is one binary that Bazel builds with `bazelisk build //factory/workflow-worker/cmd/tbhbdev-workflow-worker`. It needs network access to the Temporal frontend and, when TLS is on, read access to the certificate files.

## Unknown

The repository holds no deployment definition for the worker. Where it runs, how it gets its certificates, and which Temporal server and namespace it uses in production are unknown. The maintainer who adds the first deployment resolves these and updates this page.

The defaults are `localhost:7233`, the namespace `workflows`, and the task queue `coordination`.
