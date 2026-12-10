---
type: Architecture Overview
title: Architecture decisions
description: Design choices visible in the events module and its deployment.
tags: [architecture, events]
status: stable
---

# 9. Architecture decisions

| Choice | Consequence |
| --- | --- |
| Keep the envelope as a public Go package. | Go modules share encoding and identity rules without depending on the event process or its internal packages. [Decision record](decisions/0001-keep-the-envelope-public.md) |
| Keep liveness and readiness separate. | The server can continue answering liveness requests while it stops reporting readiness before shutdown. [Health server](../../../events/internal/adapters/httpserver/httpserver.go) |
| Let the caller supply the store. | Intake can normalize events in handler tests. The store implementation owns persistence, retry deduplication, and conflict detection. [Store contract](../../../events/internal/domain/intake/github.go) |
