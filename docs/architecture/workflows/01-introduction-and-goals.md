---
type: Architecture Overview
title: Introduction and goals
description: What the workflows worker does today and the goals it serves.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 1. Introduction and goals

## Summary

The `serve` command of `tbhbdev-workflows` in `factory/workflows` runs the Temporal worker of the factory. It polls the `factory` task queue and answers `GET /healthz` and `GET /version` over HTTP. `Register` in `internal/cmd/serve` adds the `Issue`, `PR`, and `Plan` workflows and the admission activity. Each workflow returns the routing input from its opening signal.

## Goals

- Run workflows and Temporal activities on one Temporal task queue, `factory`.
- Report readiness: `/healthz` answers 200 only while the worker polls.
- Connect to Temporal in plaintext or over Transport Layer Security (TLS), chosen by flags.
- Run under a Temporal worker deployment version. Pass `--deployment-name` to use the binary's version as the build ID, or specify a build ID with `--build-id`.
- Drain the worker and the HTTP server when the process gets a signal.

## Users

- Contributors start workflows and read their results through a Temporal client.
- Maintainers add workflows and Temporal activities to the worker and review those changes.

The [workspace](workspace.dsl) extends the [root workspace](../factory/workspace.dsl). It adds the `workflows` system and the Temporal server the system depends on.
