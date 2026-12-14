---
type: Architecture Overview
title: 4. Solution strategy
description: The design of the generated routes and HTTP adapter.
tags: [architecture, api]
status: stable
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# 4. Solution strategy

Generate the router and typed server interface from the OpenAPI contract. The HTTP adapter supplies the operations that the router calls and runs the listener. For clients, the Go generator reads the same contract.

Use the same executable for serving and for probing the configured listener. Each invocation runs one command. The probe checks the listener through HTTP.

[Server generation](../../../factory/api/openapi/BUILD.bazel) · [HTTP adapter](../../../factory/api/internal/adapters/httpin/httpin.go) · [Probe adapter](../../../factory/api/internal/adapters/healthprobe/healthprobe.go)
