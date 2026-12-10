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

The workflow worker in `factory/workflow-worker` runs the Temporal workflows of the factory. Today it registers one workflow, `ping`, and one activity, `echo`. They show that the worker connects to Temporal and completes a task end to end. Other factory workflows are future work.

## Goals

- Run workflows and activities on one Temporal task queue, `coordination` by default.
- Connect to Temporal in plaintext or over Transport Layer Security (TLS), chosen by flags.
- Stop cleanly when the process gets an interrupt or termination signal.
- Build the worker as a Go binary that Bazel builds and checks.

## Users

- Contributors start workflows and read their results through a Temporal client.
- Maintainers add workflows and activities to the worker and review those changes.

The [workspace](workspace.dsl) extends the [root workspace](../factory/workspace.dsl). It adds the `workflows` system and the Temporal server the system depends on.
