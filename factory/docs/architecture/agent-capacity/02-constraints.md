---
type: Architecture Overview
title: Constraints
description: The module layout, import contract, and Bazel checks that bound the agent-capacity code.
tags: [architecture, go, agent-capacity]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-11T00:00:00Z"
---

# 2. Constraints

## Module layout

The module has one program at `cmd/agent-capacity`, and every other package sits under `internal/`, one directory per package (`go-layout-004` and `go-layout-006`). The module is listed in the root `go.work`, and it has its own `go.mod`, `go.sum`, `README.md`, and `OWNERS`.

## Import contract

`.go-arch-lint.yml` classifies every package as a component with an explicit `mayDependOn` list and an explicit `canUse` list of vendors (`go-boundaries-006`). A vendor that a component doesn't list is refused, so `cmd` uses no vendor at all and only `cli` uses the support, configuration, and OpenTelemetry API packages.

## Bazel checks

| Check | What it enforces |
| --- | --- |
| `go_arch_lint_test` | Every import edge appears in `.go-arch-lint.yml`. |
| `golangci_lint_test` | Lint and format rules hold for every Go file. |
| `go_deadcode_test` | No unreachable function remains in the module. |
| `go_fix_test`, `go_mod_tidy_test` | The pinned `go fix` has no diff and the module files are tidy. |
| `govulncheck_test`, `go_mod_scan_test` | Dependencies pass the vulnerability and module scans. |
| `//factory:go_service_conformance_test` | The module meets the layout and lifecycle rules for services. |
