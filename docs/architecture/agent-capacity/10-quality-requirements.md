---
type: Architecture Overview
title: Quality requirements
description: The scenarios for freshness, shutdown, and boundary checks, each with the check that covers it.
tags: [architecture, go, agent-capacity]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-11T00:00:00Z"
---

# 10. Quality requirements

| Scenario | Expected result | Check |
| --- | --- | --- |
| A package imports an adapter from the domain layer. | The build fails. | `//factory/agent-capacity:go_arch_lint_test` |
| `cmd/agent-capacity` imports anything but `internal/cli`. | The build fails. | `//factory/agent-capacity:go_arch_lint_test` |
| One account's quota snapshot is invalid. | The other accounts still export. | Tests of `internal/spool` and the quota sources |
| An account runs nothing after its quota window resets. | The quota window reads 0 with freshness `reset`. | Tests of `internal/capacity` |
| The process gets an interrupt or termination signal. | Pending metrics flush and the exporters shut down within a bounded time. | Pull request review of `cmd/agent-capacity` and `internal/cli` |
| The module drifts from the service layout. | The conformance check reports it. | `//factory:go_service_conformance_test` |
