# Go performance standard

## Purpose

Use this standard to keep the Go command-line tool fast to start and small to ship.
Each budget names its input, margin, and enforcing job, so a regression fails a check instead of a reader's patience.

## Scope

This standard applies to the Go command-line binary and the packages linked into it, on each supported operating system and architecture.
It does not cover request latency, which is measured separately.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `go-performance-001` | `must` | Take each budget's baseline from the first native release build, separately for each supported platform and pinned toolchain. | A baseline from another build or platform does not describe the binary it gates. | Pull request review |
| `go-performance-002` | `must` | List each budget in the Budgets table with its input, margin, and enforcing job. | A reader can find what a budget measures, how much it allows, and which job fails. | Pull request review |
| `go-performance-003` | `must` | Change a budget's baseline or margin only in a reviewed pull request that shows before and after evidence. | A reviewer can see what a budget change allows. | Pull request review |
| `go-performance-004` | `must` | Repeat the evidence for a budget change when the pinned toolchain changes. | A new toolchain can move every baseline. | Pull request review |
| `go-performance-005` | `must` | Gate a deterministic budget on pull requests with an affected, cached Bazel test. | A pull request fails on the change that broke the budget, without rerunning unaffected work. | Pull request review |
| `go-performance-006` | `must` | Measure time budgets only in the nightly job, on quiet native runners. | Shared pull request runners give noisy timings. | Pull request review |
| `go-performance-007` | `must` | Never gate a pull request on a clock column or a wall-clock reading. | A gate must give the same result on a rerun. | Pull request review |
| `go-performance-008` | `should` | Keep results in CI artifacts and explain a regression with `pprof` or a trace. | A reviewer can see where the time or memory went. | Pull request review |

### Budgets

Each margin is an initial value. It stays in force until a reviewed pull request changes it under `go-performance-003`.

| Budget | Input | Margin | Job |
| --- | --- | --- | --- |
| Startup imports | The transitive Go import graph rooted at the version and hook dispatch packages. | Zero imports of `cuelang.org/go`, `go-git`, `go-github`, OpenTelemetry exporters, or terminal style libraries. The failure lists the import chain. | Affected Bazel import graph test. |
| Linked init | `GODEBUG=inittrace=1` output of the linked binary run with `--version`, with pinned environment and runtime settings. | CUE absent from the init allowlist. Init bytes and allocations at most baseline plus 10%. | Affected Bazel test that runs the binary as a data dependency. |
| Hot allocations and IO | `testing.AllocsPerRun` on root construction, configuration load from fixtures, and hook dispatch with fakes. | Measured count per path plus a small fixed slack. No configuration, socket, exporter, or terminal query while constructing the command tree. | Affected Bazel test. |
| Release bytes | The reproducibly linked release asset for each operating system and architecture. | At most the first measured size plus 5% under the same strip and stamp settings. A cross-built asset needs only a byte count. | Affected Bazel test. |
| Command timing | `hyperfine` timing of the release binary for `--version`, `--help`, and the hook fixture, with telemetry off and with a local collector. | The p95 is at most 20% above the median of the last ten comparable nightly p95 values. | Nightly timing job. |
| Benchmark change | Go benchmarks run with `-benchmem -count=20` on a baseline and a candidate revision, compared with `benchstat`. | A change worse than 10% with p < 0.05 is flagged and compared with the trailing history. | Nightly timing job. |
| Size change | The release asset size on each platform, archived each night. | Any size change is recorded for review. | Nightly timing job. |
| Peak resident memory | The peak resident memory of each timed command. | At most 25% above its trailing median. | Nightly timing job. |
| Telemetry flush | A command run against a stalled collector. | Total flush stops at the 100 ms shutdown deadline and keeps the exit status. | Nightly timing job, with a watchdog. |

**Retired IDs (never reused)**: none.

## How it's checked

Reviewers check each budget row against `go-performance-002` and each change against `go-performance-003`.
The Budgets table names the job that enforces each budget. A budget whose job is not yet merged is checked by pull request review until it lands. Then change its `enforced_by` entries to the test target or job.

A nightly regression files an issue. The design records the full measurement method.

## Exceptions

A `must` rule requires compliance unless an applicable exception allows a departure. A `should` rule allows a departure when the author explains the reason.

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Telemetry and startup design](../../factory/docs/designs/go-cli-bootstrap/F-telemetry-and-startup.md)
