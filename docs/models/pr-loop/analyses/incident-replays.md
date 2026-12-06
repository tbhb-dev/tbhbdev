# Replaying incidents in the PR loop

The build brief supplies the incident summaries. The fixtures replay the reported conditions against the TLA+ orchestrator. Where the specification abstracts a condition away, the replay supplies the closest available input and records the difference. Trigger IDs come from the published fault table. [Orchestrator specification](../specs/tla/Orchestrator.tla) · [Fault table](../../../../lib/semconv/tests/fixtures/fault-table.md)

## Unresolved threads blocked an approved PR

- **Expected trigger and outcome.** The platform requires resolved review threads, and an approved PR still has an open thread. The platform blocks the PR from merging.
- **Actual trigger and outcome.** The model has no thread-resolution signal. Its `findings` flag represents blocking review verdicts. The approval path leaves `findings` at `FALSE`. With passing CI and current-head approval, `Enqueue` sets `queued` to `TRUE`. The Temporal Logic Checker (TLC) produces a `ThreadsBlockEnqueue` counterexample.
- **Tree decision.** No tree change. The published policy approves disabling required thread resolution for this repository. A model for a repository that requires resolution would need a separate platform gate and a trigger for its refusal. [Approved ruleset change](../../../../factory/cli/src/tbhbdev/admin/approved_changes.toml#L1-L7)

## Stale build files failed a merge group

- **Expected trigger and outcome.** `queue.4.2` (ejected, real failure). Stale build files fail the merge group. The loop routes the failure to a CI fix.
- **Actual trigger and outcome.** The fixture supplies the failure by selecting `QueueRun`'s ejection branch with no conflict. `ejected` makes `NeedsFix` true and `DispatchFix` starts a fix while budget remains. `QueueFailureRoutesToFix` holds through the seven-state replay. The model sees the ejection. The failing check supplies the stale-file diagnosis.
- **Tree decision.** No tree change. The existing `queue.4.2` trigger covers a real merge-group failure and already calls for a CI fix. [Fault table](../../../../lib/semconv/tests/fixtures/fault-table.md)

## Re-reviews counted against the round limit

- **Expected trigger and outcome.** `review.2.3` (budget exceeded). Once the recorded review count exhausts the allowance, the loop returns `needs_model` when it tries to dispatch another review. The default allowance is three. [Review decision](../../../../factory/cli/src/tbhbdev/merge/loop_decide.py)
- **Actual trigger and outcome.** `MaxFix` limits fix dispatches. `DispatchReview` has no budget check. After CI passes on the fourth head, `DispatchReview` starts a review and `ReviewDone` records its approval. The checker produces a `ReviewBudgetHolds` counterexample. The fixture introduces a conflict with main after each of the first three approvals to produce new heads.
- **Tree decision.** Defer the change until the goal-function rebuild reproduces its baseline. The existing `review.2.3` entry identifies the review budget. The rebuilt review tree should show which dispatches consume it and when to escalate. [Verification baseline](../README.md#verification-baseline)

## Later incidents

The checkout search covered filenames and contents for the coordinator's state file and for incident descriptions. The checkout contains a catalog of signals and responses. The coordinator's state file is absent from the checkout. Searching that file for later incidents remains pending.

## Run the replays

```sh
timeout 600 bazelisk test //docs/models/pr-loop/testdata:unresolved_threads_test //docs/models/pr-loop/testdata:stale_build_files_test //docs/models/pr-loop/testdata:rereview_budget_test
```

The thread and review-budget tests require counterexamples to `ThreadsBlockEnqueue` and `ReviewBudgetHolds`. The queue-failure test checks `QueueFailureRoutesToFix` in seven states at depth seven.
