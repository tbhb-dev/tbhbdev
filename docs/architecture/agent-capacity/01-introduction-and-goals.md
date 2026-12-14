---
type: Architecture Overview
title: Introduction and goals
description: What agent-capacity does, who runs it, and the goals its import contract protects.
tags: [architecture, go, agent-capacity]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-11T00:00:00Z"
---

# 1. Introduction and goals

## Summary

`agent-capacity` reads quota windows that track plan usage for Claude Code, Codex, and Antigravity from local quota sources and exports them as OpenTelemetry metrics. It lives in the Go module `factory/agent-capacity` and runs as one static binary in a container image.

## Users

- Operators run `serve` as a long-lived collector and run `probe` on a timer under each account's own login.
- Agent sessions run the `statusline` hook, which stores a quota snapshot of the Claude plan quota windows.
- Maintainers change the module and review those changes.

## Goals

- Keep the policy that turns readings into capacity quota windows free of file, process, and network code.
- Keep each import edge between packages in `.go-arch-lint.yml`, so that `go_arch_lint_test` refuses any edge that file doesn't list.
- Limit `cmd/agent-capacity` to one call into `internal/cli`.
- Keep the hook command quick, local, and exit 0 in every case.
