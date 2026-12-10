---
type: Architecture Overview
title: Architecture decisions
description: The decisions recorded for the workflows worker.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 9. Architecture decisions

One decision is recorded for the workflows worker:

- [The worker reads its settings from flags only](decisions/0001-the-worker-reads-its-settings-from-flags-only.md)

The shape of the worker follows the Go command-line [design](../../designs/go-cli-bootstrap/README.md): business rules live in plain Go code and stay the same when Temporal takes over scheduling and retries. Record another decision when the worker gains its first factory workflow, and link it here.
