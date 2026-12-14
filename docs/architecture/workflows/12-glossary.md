---
type: Architecture Overview
title: Glossary
description: The Temporal terms the workflows pages use.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 12. Glossary

| Term | Meaning |
| --- | --- |
| Temporal activity | A function that a Temporal workflow runs through Temporal, with its own timeout. |
| Temporal namespace | The Temporal partition that holds the workflows. The default is `default`. |
| task queue | The queue that the worker polls for tasks. The name is `factory`. |
| Transport Layer Security (TLS) | The protocol that encrypts the connection to Temporal. |
| Worker | The process that polls a task queue and runs workflows and Temporal activities. |
| Worker deployment version | The pair of `--deployment-name` and `--build-id` that Temporal routes tasks by. |
| Temporal workflow | A function whose steps Temporal records and can replay. |
