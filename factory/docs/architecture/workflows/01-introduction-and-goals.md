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

The workflow worker in `factory/workflow-worker` runs the Temporal workflows of the factory. Today it registers one workflow, `ping`, and one activity, `echo`. They prove that the worker reaches Temporal and runs a task end to end. No factory workflow beyond them exists yet.

## Goals

- Run workflows and activities on one Temporal task queue, `coordination` by default.
- Connect to Temporal in plaintext or over TLS, chosen only by flags.
- Stop cleanly when the process gets an interrupt or termination signal.
- Keep the worker a single Go binary that the build and the checks can reach.

## Users

- Contributors start workflows and read their results through a Temporal client.
- Maintainers add workflows and activities to the worker and review those changes.

The [workspace](workspace.dsl) extends the [root workspace](../factory/workspace.dsl). It adds the `workflows` system and the Temporal server it depends on.
