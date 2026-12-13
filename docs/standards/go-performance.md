---
type: Standard
id: go-performance
practice: software-development
title: Go performance standard
description: Start-time and size budgets for the Go command-line tool, each tied to the job that enforces it.
status: active
owner: tools
updated: "2026-12-08"
---

# Go performance standard

## Purpose

Use this standard to limit the start time and size of the Go command-line tool.
Each budget states an input, a margin, and the job that enforces it. A regression then fails a check.

## Scope

This standard applies to the Go command-line binary and the packages linked into it on every supported platform.
It doesn't cover request latency, which has its own measurement.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `go-performance-001` | `must` | Take each budget's baseline from the first native release build. Measure each platform and each pinned toolchain separately. | A baseline from another build or platform doesn't describe the binary it gates. | Pull request review |
| `go-performance-002` | `must` | Define each budget's input and margin in the budget test or nightly job that enforces it. | The enforcing check shows what each budget measures and how much it allows. | Pull request review |
| `go-performance-003` | `must` | Change a budget's baseline or margin in a reviewed pull request that shows before and after evidence. | A reviewer can see what a budget change allows. | Pull request review |
| `go-performance-005` | `must` | Gate a deterministic budget on pull requests with an affected, cached Bazel test. | A pull request fails on the change that broke the budget, without rerunning unaffected work. | Pull request review |
| `go-performance-006` | `must` | Measure time budgets in the nightly job on quiet native runners. | Shared pull request runners give noisy timings. | Pull request review |
| `go-performance-007` | `must` | Never gate a pull request on a clock column or a wall-clock reading. | A gate must give the same result on a rerun. | Pull request review |
| `go-performance-008` | `should` | Keep results in CI artifacts and explain a regression with `pprof` or a trace. | A reviewer can see where the time or memory went. | Pull request review |

**Retired IDs (never reused)**: `go-performance-004`.

## How it's checked

Reviewers read the budget in its test or nightly job and check the evidence for each change against `go-performance-003`.

A nightly regression files an issue. The design records the full measurement method.

## Exceptions

A `must` rule requires compliance unless an applicable exception allows a departure. A `should` rule allows a departure when the author explains the reason.

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Telemetry and startup design](../../factory/docs/designs/go-cli-bootstrap/F-telemetry-and-startup.md)
