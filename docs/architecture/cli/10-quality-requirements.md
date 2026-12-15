---
type: Architecture Overview
title: Quality requirements
description: The startup and reliability scenarios of tbhbdev-next, each paired with the budget or test that checks it and the nightly job that tracks it.
tags: [architecture, go, quality]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: claude-sonnet-5-5
    at: "2026-12-09T09:00:00Z"
---

# 10. Quality requirements

<!-- cspell:words releasebytes -->

## Quality tree

```mermaid
flowchart LR
    Q[Quality of tbhbdev-next]
    Q --> S[Startup]
    Q --> R[Reliability]
    S --> S1[Light import graph]
    S --> S2[Small init cost]
    S --> S3[Few hot allocations]
    S --> S4[Small release assets]
    S --> S5[Stable start time]
    R --> R1[Telemetry never holds the result]
    R --> R2[No data races]
    R --> R3[Refusals are bounded]
```

Agent sessions start `tbhbdev-next` for each hook call, so start time and size matter more than throughput. A hook that can't answer in time blocks the agent that waits for it, so a failing dependency must not change the result.

## Startup scenarios

Every scenario pairs with a budget or a test. A test that enforces a budget also plants a regression and expects the gate to fail on it.

| Scenario | Budget | Check |
| --- | --- | --- |
| A change adds CUE, a Git library, the GitHub client library, an OpenTelemetry exporter, or a terminal style library to the dependency graph of the root binary or the fixture hook. | The graph contains none of those modules. | `TestStartupImports` in [budget_test.go](../../../factory/cli/internal/budget/budget_test.go) |
| A change adds a package that the linked binary initializes, or grows its init cost. | The listed packages initialize and no others, and init bytes and allocations stay within 10% of the baseline. The test runs on Linux amd64 alone. | `TestLinkedInit` and `TestPlantedInitRegression` in [budget_test.go](../../../factory/cli/internal/budget/budget_test.go) |
| A change adds allocations to building the root command or dispatching a fixture hook. | Root construction allocates at most 17 times, and fixture hook dispatch with a fake command at most 2. | `TestHotAllocations` in [budget_test.go](../../../factory/cli/internal/budget/budget_test.go) |
| A change grows a release binary. | Each of the four release assets stays within 5% of its first measured size. | `TestReleaseBytes` in [releasebytes_test.go](../../../factory/cli/internal/releasebytes/releasebytes_test.go) |
| A change slows the version command or the fixture hook. | The p95 of each timed command stays within 120% of the median of the last ten nightly p95 values. | Job `cli-startup-timing` in [mutation-nightly.yml](../../../.github/workflows/mutation-nightly.yml) |
| The nightly build of the release binary grows. | The size stays within 105% of the median of the last ten nightly sizes. | Job `cli-startup-timing` |

## Reliability scenarios

| Scenario | Budget | Check |
| --- | --- | --- |
| The telemetry collector is off, denied, rejects the export, or never answers. | The command keeps its exit code and its output, and returns within the flush deadline. | `TestObserveKeepsResultWhenExportFails` in [observe_test.go](../../../factory/support/telemetry/observe_test.go) |
| The collector never answers while a fixture hook runs. | The telemetry flush timeout is 100 ms, and the nightly fixture hook with a stalled collector stays within 100 ms of the fixture hook with telemetry off. | `TestFlushSharesDeadline` in [export_test.go](../../../factory/support/telemetry/export_test.go), and the `hook.stalled` alert of job `cli-startup-timing` |
| A Go test passes alone but fails under concurrency. | Each affected Go test passes 20 repeated runs with the race detector on. | Job `go-race-stress` in [mutation-nightly.yml](../../../.github/workflows/mutation-nightly.yml) |
| The repository reader meets a refused request, a failed reservation, or an expired deadline. | The reader returns the matching error and sends no more requests than the table in [section 11](11-risks-and-technical-debt.md) lists. | `TestRepositoryFailsSafely` and `TestRepositoryRefusesBeforeSending` in [githubrepo_test.go](../../../factory/cli/internal/adapters/githubrepo/githubrepo_test.go) |

## Nightly results

The nightly workflow runs `cli-startup-timing` and `go-race-stress` on a schedule. The timing job times five commands with 20 samples each after 5 warmup runs: the version command with telemetry off and on, and the fixture hook with telemetry off, on, and against a stalled collector. It uploads a `startup-report-<sha>` artifact with p50, p95, the release size, the trailing medians, and the alerts. An alert makes the job open an issue titled `Nightly startup timing is over budget`. A race failure uploads its log as `go-race-stress-<sha>`.

No scheduled run has finished yet, so this section doesn't list results. Record the first passing report and the race job run here when they exist.
