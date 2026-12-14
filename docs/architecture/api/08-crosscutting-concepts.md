---
type: Architecture Overview
title: 8. Crosscutting concepts
description: Configuration, output, and HTTP limits.
tags: [architecture, api]
status: stable
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# 8. Crosscutting concepts

Both `serve` and `healthcheck` read `api.listen` through the shared configuration loader. An explicit `--listen` flag takes precedence over `TBHBDEV_API_LISTEN`, followed by the file setting and then the built-in default.

When a command fails, shared support turns the error into a diagnostic and an exit status. For `version`, the output settings select text or JSON.

At the listener, the HTTP adapter applies a zero-byte read limit to request bodies. It sets separate timeouts for headers, reads, writes, and idle connections.

[Command wiring](../../../factory/api/internal/cli/cli.go) · [Server limits](../../../factory/api/internal/adapters/httpin/httpin.go)
