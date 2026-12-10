---
type: Architecture Overview
title: Context and scope
description: The systems around the workflows worker and the one interface it uses.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 3. Context and scope

The view `Context` in [workspace.dsl](workspace.dsl) shows a contributor who starts workflows that the workflows system runs through Temporal. The render test builds the diagrams from the workspace, and no exported diagram is committed.

| Neighbor | Direction | Interface |
| --- | --- | --- |
| Contributor | Starts workflows and reads results | A Temporal client. The worker doesn't serve this interface. |
| Temporal | The worker connects out to it | gRPC to the frontend at `-address`, in the namespace `-namespace`. The worker polls the task queue `-task-queue` and reports results. |

The worker accepts no inbound connection. Its flags are in the [README](../../../workflow-worker/README.md).

## Out of scope

Running the Temporal server itself, and the workflows that later changes add.
