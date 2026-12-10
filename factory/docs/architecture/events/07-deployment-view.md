---
type: Architecture Overview
title: Deployment view
description: Packaging, container execution, and the deployment health probe.
tags: [architecture, events]
status: stable
---

# 7. Deployment view

The [OCI image build](../../../events/container/BUILD.bazel) packages the Go executable in a distroless static image for Linux on amd64 and arm64. It runs as UID and GID 65532 and declares port 8080. A release attaches the image digest and the Compose file hash to its metadata. [Events service README](../../../events/README.md)

The [Compose definition](../../../../ops/apps/events/compose.yaml) starts `serve` from an image pinned by digest. It uses the `runsc` runtime, a read-only filesystem, and capped resources. It probes liveness every 30 seconds with the image's `healthcheck` command. The service keeps its readiness state in memory and has no data volume.
