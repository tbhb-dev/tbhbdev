---
type: Architecture Overview
title: 7. Deployment view
description: The image, runtime settings, and listener.
tags: [architecture, api]
status: stable
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# 7. Deployment view

For Linux AMD64 and ARM64, the release workflow builds distroless images. Each image runs `tbhbdev-api serve` as user `65532` and exposes port `8080`.

Compose takes a digest-pinned image. It uses the `runc` runtime with a read-only filesystem and drops all capabilities. The API resolves PgBouncer through Docker's embedded DNS on the shared Postgres network.

By default, the service listens on `:8080`. Compose publishes it at `127.0.0.1:18080` for the deploy agent. Probes on the listener use the paths in the [OpenAPI contract](../../../factory/api/openapi/api.yaml). See [risks and technical debt](11-risks-and-technical-debt.md) for the proxy configuration.

[Release workflow](../../../.github/workflows/release-components.yml) · [Image definition](../../../factory/api/container/BUILD.bazel) · [Compose manifest](../../../ops/apps/api/compose.yaml)
