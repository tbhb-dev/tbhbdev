---
type: Architecture Overview
title: Context and scope
description: The contributor and the factory API around the web app, and what crosses each boundary.
tags: [architecture, web]
status: draft
---

# 3. Context and scope

## Neighbors

| Neighbor | Direction | What passes |
| --- | --- | --- |
| Contributor | In and out | Page requests over HTTPS, and pages back. |
| Factory API | Out and back | HTTPS requests to the endpoints in `factory/api/openapi/api.yaml`, and the JSON responses. |

The factory API serves `/v1/version`, `/healthz`, and `/readyz` today, and its contract defines no endpoint for richer factory state yet.

## Out of scope

The web app doesn't write to GitHub, run agents, or store factory state. The factory API holds state.

The `Context` view of the [workspace](workspace.dsl) shows these neighbors.
