# Temporal workflow verification with `Dafny`

<!-- cspell:words Dafny dafny prworkflow -->

## Question

Can `Dafny` verify the factory's Temporal workflows one by one, alongside or instead of the methods from the earlier formal-verification spike?

## Decision

Keep TLA+ as the primary verifier for concurrent workflow orchestration and temporal liveness, and don't commit raw `dafny translate go` output into `factory/workflow-worker`. `Dafny` verifies inductive safety invariants and bounded loop termination in around one second per workflow without state-space bounds, but it doesn't natively model temporal fairness (`<>`, `~>`, `WF_vars`) and its generated Go code is non-idiomatic and fails `go build` as emitted.

## Setup

| Item | Value |
| --- | --- |
| Host | macOS arm64 (`Darwin 27.2.0`) |
| `Dafny` | `4.11.0+fcb2042d6d043a2634f0854338c08feeaaaf4ae2` |
| Go | `1.27.5` (`darwin/arm64`) |

## Workflow coverage (AC1)

This spike specifies and verifies the PR orchestrator and self-improvement workflows with `dafny verify`:

| Workflow | Spec | Lines | Obligations | Result | Wall time | Raw output |
| --- | --- | ---: | ---: | --- | ---: | --- |
| PR orchestrator | [pr_workflow.dfy](pr_workflow.dfy) | 321 | 14 | 14 verified, 0 errors | 1.44 s | [pr_verify.txt](raw/pr_verify.txt), [pr_verify.csv](raw/pr_verify.csv) |
| Self-improvement loop | [self_improvement_workflow.dfy](self_improvement_workflow.dfy) | 120 | 6 | 6 verified, 0 errors | 0.83 s | [self_improvement_verify.txt](raw/self_improvement_verify.txt), [self_improvement_verify.csv](raw/self_improvement_verify.csv) |

Line counts trace to [loc.txt](raw/loc.txt).

`pr_workflow.dfy` models the state machine and safety invariants from `Orchestrator.tla` (`MergeSatisfiesTier`, `MergeWasGreen`, `ReviewOnlyOnGreen`, `OneRoundAtATime`), plus a deterministic `DecideNextAction` function. `self_improvement_workflow.dfy` models the bounded observe-propose-verify-apply loop with at-most-once apply (`appliedCount <= 1`) and a `decreases` termination proof (`RunBounded`).

## Seeded bugs (AC2)

[seeded_bugs.dfy](seeded_bugs.dfy) (64 lines) tests the six seeded configurations from `docs/models/pr-loop/specs/tla/*.cfg`. Running `dafny verify` completed in 1.10 s with 2 verified and 7 errors ([seeded_bugs_verify.txt](raw/seeded_bugs_verify.txt)).

| Configuration | Expected | `Dafny` result | How `Dafny` checks it |
| --- | --- | --- | --- |
| `platform_gate` | Violates `MergeSatisfiesTier` | Caught (4 errors across tiers 0 to 2) | Direct `ensures` failure on `StateOK` |
| `platform_gate_dismiss` | Holds | Verified | `StepEnqueueAndMerge` `ensures` clause holds |
| `bot_bug` | Violates `Terminates` | Caught (1 error) | `ProgressInvariant` fails on tier-0 approval kept across merge |
| `bot_bug_watchdog` | Holds | Verified | `ProgressInvariant` holds when `watchdog` is true |
| `no_reconcile` | Violates `Terminates` | Caught (1 error) | `ProgressInvariant` fails when `ciSeen` misses `ci` |
| `no_ack` | Violates `EscalationsAcknowledged` | Caught (1 error) | `AckInvariant` fails when `ackGoal` is false |

`Dafny` catches `platform_gate`, `bot_bug`, `no_reconcile`, and `no_ack`, with an important modeling caveat: `bot_bug`, `no_reconcile`, and `no_ack` are temporal liveness properties in TLA+ (`Terminates`, `EscalationsAcknowledged` under weak fairness `WF_vars`). `Dafny` has no built-in temporal logic or fairness operator, so the spec encodes those checks as single-state progress invariants (`ProgressInvariant`, `AckInvariant`).

## Go output and cost per workflow (AC3)

### Go output and integration

Running `dafny translate go --no-verify` produced ([go_translate.txt](raw/go_translate.txt)):

| Workflow | Generated Go lines (without runtime) | Runtime lines (`--include-runtime`) | Translate time |
| --- | ---: | ---: | ---: |
| `pr_workflow.dfy` | 1,308 (`PrWorkflow.go`: 1,289) | 4,494 (`dafny.go`: 3,216, `dafnyFromDafny.go`: 1,278) | 0.53 s |
| `self_improvement_workflow.dfy` | 728 (`SelfImprovementWorkflow.go`: 709) | shared runtime | 0.42 s |

Raw `dafny translate go` output doesn't fit `factory/workflow-worker` as is:

1. **Toolchain dependency:** `dafny translate go` exits with code 3 when `goimports` is absent from `PATH`.
2. **Broken module import:** even with `--go-module-name=example.com/prworkflow` and `--include-runtime`, `go build ./...` fails with `System_/System_.go:7:2: package dafny is not in std` because emitted files import `"dafny"` instead of the module-qualified path.
3. **API friction:** generated signatures use `Dafny` runtime types (`_dafny.Int`, `_dafny.Map`, `_dafny.Set`) and companion structs (`CompanionStruct_Default___`), for example `Create_State_(Head _dafny.Int, ...)` and `DecideNextAction(c Config, s State) Action`.

To use generated code in a Temporal Go workflow, keep Temporal SDK calls (activities, signals, timers) in handwritten Go and call a pure `DecideNextAction` kernel through a thin adapter package that converts Go primitives to `_dafny` types and rewrites the `"dafny"` import path.

### Cost per workflow

From [pr_verify.csv](raw/pr_verify.csv) and [self_improvement_verify.csv](raw/self_improvement_verify.csv):

- **PR orchestrator:** 1.44 s wall time, 3,101,898 total Z3 resource units across 14 obligations (max single obligation: `StepReviewDone` at 0.308 s / 1,549,949 units).
- **Self-improvement loop:** 0.83 s wall time, 169,476 total Z3 resource units across 6 obligations (max single obligation: `RunBounded` at 81,745 units).
- **Authoring cost:** inductive invariants required explicit ghost predicates (`StateOK`) and one manual quantifier trigger block in `StepFixPush` (`forall h: nat | h > h'`).

### Recommendation

Don't adopt `Dafny` to replace TLA+ for Temporal workflow verification, and don't check raw `dafny translate go` output into `factory/workflow-worker`. Keep TLA+ (and Alloy for access and policy) as the workflow verification standard because Temporal workflows depend on concurrency, interleaving, and fairness-backed liveness, which TLA+ expresses directly. Revisit `Dafny` when a future workflow contains a complex sequential decision table where unbounded deductive verification of a pure Go kernel justifies maintaining a translation adapter.
