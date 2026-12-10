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

Bazel builds the worker as one binary with `bazelisk build //factory/workflow-worker/cmd/tbhbdev-workflow-worker`. It needs network access to the Temporal frontend. With Transport Layer Security (TLS) on, it also needs read access to the certificate files.

## Unknown

The repository contains no deployment definition for the worker. These facts are unknown:

- Where the worker runs.
- How the worker gets its certificates.
- Which Temporal server and namespace it uses in production.

The maintainer who adds the first deployment resolves these facts and updates this page.

The defaults are `localhost:7233`, the namespace `workflows`, and the task queue `coordination`.
