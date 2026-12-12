# Rust and Verus for Temporal workflows

<!-- cspell:words verus temporalio protoc rustc rustup vstd z3 liveness acked -->

## Question

Do Temporal workflows written in Rust let `Verus` prove each one?

## Answer

**No directly, yes via a synchronous core — and we recommend against adopting it.**

`Verus` (`0.2026.12.06`) cannot verify `async fn` Temporal workflows directly: `.await` lowers to an opaque `impl Future` state machine and drops postconditions (probed in [async probe output](outputs/verus-async-probe.txt)), and `temporalio-sdk` proc-macros (`#[workflow]`, `#[workflow_methods]`, `#[activities]`) expand into async traits outside `verus!`. Extracting the workflow's state machine into a pure synchronous Rust module (`verus/pr_loop_model.rs`) lets `Verus` prove all four safety invariants (`16 verified, 0 errors` in 3.371 s in [model output](outputs/verus-model.txt)), while an unverified `async fn` Temporal shell ([main.rs](src/main.rs)) drives activities on `temporalio-sdk` `1.4.0`.

## AC1: PR workflow on Temporal Rust SDK with Verus proofs

The Rust PR workflow (`PrWorkflow`) ran end-to-end on `temporalio-sdk` `1.4.0` against `temporal` `1.10.1` (Server `1.32.2`), executing a Tier-2 PR through a head-1 CI failure, a fix round to head 2, a passing CI run, two reviewer approvals (`r1` and `r2`), and merge queue completion (`merged: true`, `merged_head: 2`, `fixes: 1`). See [Temporal run output](outputs/temporal-run.txt).

The pure state machine in [pr_loop_model.rs](verus/pr_loop_model.rs) proves the four safety invariants from `Orchestrator.tla` (`MergeSatisfiesTier`, `MergeWasGreen`, `ReviewOnlyOnGreen`, `OneRoundAtATime`) across all transitions (`16 verified, 0 errors`, 2.46 s user / 3.371 s wall). See [model output](outputs/verus-model.txt).

## AC2: Seeded bugs caught by Verus

`Verus` checks inductive state invariants, not temporal logic (`<>`, `~>`, `WF_vars`). Safety bugs fail directly; liveness bugs pass safety verification and are only caught if restated as per-state enabledness invariants (`no_stuck_idle` in [seeded_liveness.rs](verus/seeded_liveness.rs)), without checking fairness over infinite traces.

| Configuration | Property in `Orchestrator.tla` | `Verus` result | Raw output |
| --- | --- | --- | --- |
| `design` | All safety + `Terminates` | Verified (`16 verified, 0 errors`; `check_design` passes) | [verus-model.txt](outputs/verus-model.txt), [verus-liveness-configs.txt](outputs/verus-liveness-configs.txt) |
| `platform_gate` | `MergeSatisfiesTier` (safety) | Caught directly (`enqueue` postcondition fails, `15 verified, 1 errors`) | [verus-platform-gate-fail.txt](outputs/verus-platform-gate-fail.txt) |
| `platform_gate_dismiss` | `MergeSatisfiesTier` (safety) | Verified (`approvals_sound` holds inductively) | [verus-model.txt](outputs/verus-model.txt) |
| `bot_bug` | `Terminates` (liveness) | Passes safety; caught only by `no_stuck_idle` (`check_bot_bug` fails) | [verus-liveness-configs.txt](outputs/verus-liveness-configs.txt) |
| `bot_bug_watchdog` | `Terminates` (liveness) | Verified (`check_bot_bug_watchdog` passes) | [verus-liveness-configs.txt](outputs/verus-liveness-configs.txt) |
| `no_reconcile` | `Terminates` (liveness) | Passes safety; caught only by `no_stuck_idle` (`check_no_reconcile` fails) | [verus-liveness-configs.txt](outputs/verus-liveness-configs.txt) |
| `no_ack` | `EscalationsAcknowledged` (`~>`) | Not natively expressible (`Verus` has no `~>` or `WF_vars` temporal operators) | — |

## AC3: SDK maturity, Go interop, cost, and recommendation

- **SDK maturity (`temporalio-sdk` `1.4.0`, `temporalio-sdk-core` `0.13.0`)**: Works end-to-end, but has rough edges: (1) `temporalio-protos` and `prost-wkt-types` require `protoc` at build time; (2) `#[workflow_methods]` and `#[activities]` leak internal crate names (`temporalio_workflow`, `temporalio_common`, `futures`) into the caller's `Cargo.toml`; (3) `Worker::run()` returns a non-`Send` future, preventing `tokio::spawn` on multi-threaded runtimes without `LocalSet` or `tokio::join!`; (4) crates.io reports `license: non-standard`.
- **Go interop**: Temporal's gRPC and Protobuf wire protocol allows Go clients and activity workers (`factory/workflows`, `factory/workflow-worker`) to interoperate with a Rust workflow worker over task queues and JSON/Protobuf payloads with no FFI, at the cost of duplicating payload schemas in both languages.
- **Cost**: Adopting Rust + `Verus` adds `rustc` (`1.92.0+`), `protoc`, `Verus` + `z3`, and `rules_rust` to `MODULE.bazel`, requires a `language-choice-011` exception to `language-choice-005` (Go for factory workers), and still leaves the `async fn` Temporal shell unverified while requiring manual inductive invariants that TLA+ (`Orchestrator.tla`) checks automatically alongside temporal liveness.
- **Recommendation**: **Do not adopt `Verus` or rewrite Temporal workflows in Rust.** Keep factory workers in Go (`language-choice-005`), keep TLA+ for design-level safety and liveness proofs, and verify Go workflow behavior with Temporal's replay and deterministic tests.
