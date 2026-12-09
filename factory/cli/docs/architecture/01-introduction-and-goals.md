---
type: Architecture Overview
title: Introduction and goals
description: The users and goals of tbhbdev-next and the three Go module roots that hold its code.
tags: [architecture, go]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-07T00:00:00Z"
---

# 1. Introduction and goals

## Summary

`tbhbdev-next` is the Go command-line tool for tbhb-dev repositories. It lives beside the Python `tbhbdev` package in `factory/cli`. The initial command in `factory/cli/cmd/tbhbdev-next` has no behavior yet and depends on the Go standard library alone.

## Users

- Operators run the tool from a terminal to work on tbhb-dev repositories.
- Agent sessions run the tool through harness hooks and scripts, and read its output.
- Maintainers change the tool and review those changes.

## Goals

- Keep the layers of the code separate. The architecture check in `//factory/cli/go_checks` enforces which packages may import which.
- Keep use cases in domain packages under `factory/cli/internal/domain`, apart from the command wiring in `factory/cli/cmd`.
- Share configuration through one module, so that tools read settings the same way.
- Keep experimental packages in their own module, so that they don't affect the shared ones.
- Use Bazel to build, test, and check the code.

## Module roots

Each root has its own `go.mod`, and `go.work` at the repository root uses all three.

| Root | Holds |
| --- | --- |
| `factory/cli` | The `tbhbdev-next` command and its domain packages. |
| `factory/config` | Shared factory configuration. |
| `factory/support` | The home of new shared Go packages for factory tools. |
| `factory/x` | Existing experimental Go packages for factory tools. It takes no new packages. |
