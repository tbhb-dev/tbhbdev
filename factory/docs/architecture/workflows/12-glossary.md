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
| Activity | A function that a workflow runs through Temporal, with its own timeout. The worker registers `echo`. |
| Namespace | The Temporal partition that holds the workflows. The default is `workflows`. |
| Task queue | The queue that the worker polls for tasks. The default is `coordination`. |
| Transport Layer Security (TLS) | The protocol that encrypts the connection to Temporal. |
| Worker | The process that polls a task queue and runs workflows and activities. |
| Workflow | A function whose steps Temporal records and can replay. The worker registers `ping`. |
