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

| Item | Value |
| --- | --- |
| Build | `bazelisk build //factory/workflows/cmd/tbhbdev-workflows` builds the one binary. |
| Image | `//factory/workflows/container:image_multiarch`. Compose publishes its listener on `127.0.0.1:8080`, where the deploy agent checks `/version`. |
| Network | Access to the Temporal frontend at `--address`, which defaults to `localhost:7233`, in the Temporal namespace `--namespace`, which defaults to `default`. |
| Certificates | Read access to the files that the Transport Layer Security (TLS) flags name, when TLS is on. |
| task queue | `factory`, always. |
