---
type: Architecture Overview
title: 5. Building block view
description: The binary and its source packages.
tags: [architecture, api]
status: stable
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# 5. Building block view

The `Containers` view shows one API server. The `Components` view shows how the executable wires its commands and serves HTTP.

| Component | Responsibility |
| --- | --- |
| [Process entry](../../../factory/api/cmd/tbhbdev-api/main.go) | Create the signal context and exit with the command status. |
| [Command line](../../../factory/api/internal/cli/cli.go) | Load settings and dispatch commands. |
| [HTTP adapter](../../../factory/api/internal/adapters/httpin/httpin.go) | Open the listener, supply route operations, and drain requests. |
| [Generated router](../../../factory/api/internal/gen/api.gen.go) | Route requests and map operation results to HTTP responses. |
| [Service liveness probe](../../../factory/api/internal/adapters/healthprobe/healthprobe.go) | Send a health request to the running server. |

[Structurizr workspace](workspace.dsl)
