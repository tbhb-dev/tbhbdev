---
type: Architecture Overview
title: Deployment view
description: Packaging, container execution, and the deployment health probe.
tags: [architecture, events]
status: stable
---

# 7. Deployment view

The executable runs in a distroless image for Linux on amd64 and arm64. Inside the container, it uses 65532 for both its user and group IDs and listens on port 8080 by default. Releases record the image digest and a hash of the Compose file. [Image build](../../../events/container/BUILD.bazel) · [Events service README](../../../events/README.md)

Compose pins the image by digest and starts `serve`. The process runs under `runsc` with resource limits and a read-only filesystem. Every 30 seconds, Compose runs `healthcheck` inside the container. Readiness is an in-memory flag. [Compose definition](../../../../ops/apps/events/compose.yaml)
