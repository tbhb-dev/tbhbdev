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

<!-- cspell:words benchmem benchstat cuelang inittrace -->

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
| `go-performance-002` | `must` | List each budget in the Budgets table with its input, margin, and enforcing job. | A reader can find what a budget measures and how much it allows. The row also lists the job that fails. | Pull request review |
| `go-performance-003` | `must` | Change a budget's baseline or margin in a reviewed pull request that shows before and after evidence. | A reviewer can see what a budget change allows. | Pull request review |
| `go-performance-004` | `must` | Repeat the evidence for a budget change when the pinned toolchain changes. | A new toolchain can move every baseline. | Pull request review |
| `go-performance-005` | `must` | Gate a deterministic budget on pull requests with an affected, cached Bazel test. | A pull request fails on the change that broke the budget, without rerunning unaffected work. | Pull request review |
| `go-performance-006` | `must` | Measure time budgets in the nightly job on quiet native runners. | Shared pull request runners give noisy timings. | Pull request review |
| `go-performance-007` | `must` | Never gate a pull request on a clock column or a wall-clock reading. | A gate must give the same result on a rerun. | Pull request review |
| `go-performance-008` | `should` | Keep results in CI artifacts and explain a regression with `pprof` or a trace. | A reviewer can see where the time or memory went. | Pull request review |

### Budgets

Each margin is an initial value. A reviewed pull request can change it under `go-performance-003`.

| Budget | Input | Margin | Job |
| --- | --- | --- | --- |
| Startup imports | The transitive Go import graph rooted at the version and hook dispatch packages. | Zero imports of `cuelang.org/go`, `go-git`, `go-github`, OpenTelemetry exporters, or terminal style libraries. The failure lists the import chain. | Affected Bazel test of the import graph. |
| Linked init | `GODEBUG=inittrace=1` output of the linked binary run with `--version` under pinned environment and runtime settings. | CUE absent from the init allowlist. Init bytes and allocations at most baseline plus 10%. | Affected Bazel test that runs the binary as a data dependency. |
| Hot allocations and IO | `testing.AllocsPerRun` on root construction, configuration load from fixtures, and hook dispatch with fakes. | Measured count per path plus a small fixed slack. No configuration, socket, exporter, or terminal query while constructing the command tree. | Affected Bazel test. |
| Release bytes | The reproducibly linked release asset for each operating system and architecture. | At most the first measured size plus 5% under the same strip and stamp settings. A cross-built asset needs a byte count. | Affected Bazel test. |
| Command timing | `hyperfine` timing of the release binary for `--version`, `--help`, and the hook fixture, with telemetry off, then with a local collector. | The p95 stays within 20% over the median of the last ten comparable nightly p95 values. | Nightly timing job. |
| Benchmark change | Go benchmarks run with `-benchmem -count=20` on a baseline and a candidate revision, compared with `benchstat`. | The job flags a change worse than 10% with p < 0.05 and compares it with the trailing history. | Nightly timing job. |
| Size change | The release asset size on each platform, archived each night. | The job archives each size change for review. | Nightly timing job. |
| Peak resident memory | The peak resident memory of each timed command. | At most 25% over its trailing median. | Nightly timing job. |
| Telemetry flush | A command run against a stalled collector. | Total flush stops at the 100 ms shutdown deadline and keeps the exit status. | Nightly timing job, with a watchdog. |

**Retired IDs (never reused)**: none.

## How it's checked

Reviewers check each budget row against `go-performance-002` and each change against `go-performance-003`.
The Budgets table lists the job for each budget. Until that job exists, a reviewer checks the budget in the pull request. When the job exists, replace the `enforced_by` entry with the test target or job.

A nightly regression files an issue. The design records the full measurement method.

## Exceptions

A `must` rule requires compliance unless an applicable exception allows a departure. A `should` rule allows a departure when the author explains the reason.

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Telemetry and startup design](../../factory/docs/designs/go-cli-bootstrap/F-telemetry-and-startup.md)
