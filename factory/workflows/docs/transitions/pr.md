<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# PR workflow transitions

See [workflow transitions](README.md) for the naming rule and links between machines.

## Start and readiness

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `start_owned_pr` | Start with `attach` and no `skip_workflow` label | Enter `ready`, record owner, maker, criteria, and ownership, arm both timers, then act on the read. |
| `start_standalone_pr` | Start on a GitHub event with no opt-out and existing workflow ownership or canary admission | Enter `ready`, record ownership if needed, arm both timers, then act on the read. |
| `leave_standalone_pr_with_loop` | Start on a GitHub event with loop ownership, opt-out, or denied admission | Record or transfer ownership to the loop as needed and end `not_owned`. |
| `wait_for_ready_pr` | Wake in `ready` while draft or CI pending | Stay in `ready`. |
| `hold_for_split` | Wake in `ready` at a non-draft head that fails the size check | Set the hold and label `needs_split`, then signal the owner or comment once to ask for a split. |
| `launch_review` | Wake in `ready` with size and CI passing, and tier 1 allowed | Enter `review` and launch a review that excludes the maker's family when known. |
| `record_push_in_ready` | `synchronize` arrives in `ready` | Record the head and reset the outside-push counters. |
| `approve_tier_zero` | Wake in `ready` with size and CI passing, and tier 0 allowed | Post tier 0 approval, record the judged head, enter `merge`, request a slot, and arm the timer. |
| `refuse_opted_out_start` | Start with `attach` and `skip_workflow` | Record or transfer ownership to the loop as needed. Report `handed_back` with the opt-out reason and end `not_owned`. |

## Review results

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `request_slot_after_review` | Review returns `GO` at the head with green CI and `MergePR` allowing | Enter `merge`, record the judged head with tier 1, request a slot, and arm the slot timer. |
| `wait_for_ci_after_review` | Review returns `GO` at the head while CI is pending | Record the judged head in `review` and wait for CI. |
| `request_slot_after_ci` | CI turns green at the judged head in `review` and `MergePR` allows | Enter `merge` and request a slot as in [`request_slot_after_review`](#review-results). |
| `launch_findings_fix` | Review returns `BLOCK` with rounds left and `FixPR` allowing `findings` | Count the round and launch the fix, with `review` as the return stage. |
| `fault_review_round_limit` | Round three returns `BLOCK` | Count the round and take a review-round limit fault. |
| `retry_review_without_verdict` | Review ends without a verdict fewer than three times in a row at this head | Relaunch the review without counting a round. |
| `fault_review_without_verdict` | The third review in a row ends without a verdict at this head | Take a platform fault. |
| `invalidate_review_on_push` | `synchronize` moves the head in `review` or `merge` | Cancel any run, release any slot, clear judgment, approvers, and approval hold, reset outside-push counters, and go to `ready`. |
| `request_approval_after_review` | Review returns `GO` or CI turns green in `review`, with CI green at the judged head and `MergePR` asking | Record the judged head with tier 1, enter `merge`, set the approval hold, and request approval for that head. |

## Fix runs

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `launch_ci_fix` | CI turns red at a non-draft current head in `ready`, `review`, or `merge`, with fixes left and `FixPR` allowing `ci` | Release any slot, save the stage, count the attempt, and launch the CI fix. |
| `recheck_fixed_head` | Fix returns `met` with a new head and a changed patch or denied approval carry | Record the head and go to `ready` for the size, CI, and review checks. |
| `carry_approval_after_base_merge` | Fix returns `met` after a clean base merge with `JudgedHead` set, an unchanged patch, and `CarryApproval` allowing | Post approval at the new head, record it as judged, and enter `merge` to request a slot or approval after CI. |
| `resume_stage_without_push` | Fix returns `met` with the branch up to date or a failed check that now passes at the head | Return to `FixFrom`. |
| `retry_fix_run` | The first fix for this reason returns `unmet` | Relaunch with the findings. |
| `fault_fix_run` | Fix returns `broken` or a second `unmet` | Take a stuck-run fault. |
| `fault_ci_fix_limit` | CI turns red at a non-draft current head with the fix budget spent | Take a repeated CI red fault. |
| `record_head_during_fix` | `synchronize` arrives during a live fix | Record the head and compare it with the fix result's tip when the run ends. |
| `launch_base_only_fix` | Review returns `BLOCK` or CI turns red at a non-draft current head, and `FixPR` denies the original reason but allows `base` | Release the slot and launch a base fix with the current stage as its return stage. If the base is current, take a bot PR fault. |
| `retired_review_new_head_directly` | Retired | [`recheck_fixed_head`](#fix-runs) and [`invalidate_review_on_push`](#review-results) return to `ready` for the new head's checks. |

## Merge and slots

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `enqueue_with_slot` | Grant matches the live slot attempt and head in `merge`, with green CI, approval at the head, and `MergePR` allowing | Enqueue at the judged head. |
| `recover_from_ejection` | A `dequeued` event leaves the PR unmerged with an unused step that fits and meets the policy guard | Release the slot, classify the ejection, and take the next [ejection step](#ejection-steps). Any fix returns to `merge`. |
| `fault_ejection_limit` | A `dequeued` event leaves the PR unmerged after it spends its applicable steps or `FixPR` denies the remaining steps | Take a merge-queue ejection fault. |
| `expire_slot_request` | The slot timer reaches 60 minutes without a grant | Release the attempt and retry after 15 minutes. Take a wait fault after three consecutive expirations. |
| `release_refused_enqueue` | `EnqueuePR` refuses | Release the slot and read the PR again. |
| `record_merge_group` | A merge group arrives in `merge` with a live slot | Record the group run for `ClassifyEjection`. |
| `release_stale_grant` | A grant has no matching live attempt or merge eligibility no longer holds | Release the granted attempt. |
| `check_queue_wait` | The queue timer fires while GitHub still shows the PR queued | Read and rearm up to three times, then take a wait fault. |
| `request_available_slot` | In `merge`, CI turns green, the retry timer fires, or the last hold clears, with no live slot or request, approval at the judged head, and `MergePR` allowing | Request a slot and arm its timer. |
| `request_approval_in_merge` | A merge wake from CI, retry, hold release, or grant finds green CI at the judged head, no other hold, and `MergePR` asking | Release any slot, set the approval hold, and request approval for that head. |

## Ownership and holds

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `hand_back_pr` | The owner sends `hand_back` or `HandBack` allows it | Cancel the run, release the slot, transfer ownership to the loop, report `handed_back`, and end. |
| `detach_owner` | `detach` arrives | Clear the owner and comment once to ask for a split if the hold `needs_split` applies. |
| `attach_owner` | `attach` arrives for an open PR without `skip_workflow` | Record owner, maker, criteria, and ownership. Keep a known maker when the new one is unknown, and signal the owner if a split is pending. |
| `link_standalone_pr_to_issue` | A read finds a new closing reference or Development link and no owner | Send `link_pr` by signal-with-start and record the linked issue. |
| `clear_split_hold` | The size check passes at the head while `needs_split` holds | Clear the hold and remove its label. |
| `resume_after_incident` | `clear_incident` arrives and `ReleaseHold` allows it | Clear the hold and reset the cap that caused the fault. Read the PR again to proceed. |
| `hold_for_operator` | The operator sends `hold` and `HoldWork` allows it | Set the `operator` hold, cancel the run, and release any slot. |
| `release_operator_hold` | The operator sends `release` and `ReleaseHold` allows it | Clear the `operator` hold and read the PR again to proceed. |
| `accept_merge_approval` | `approve` covers `JudgedHead` and `MergePR` allows with the approver | Record the approver and clear the approval hold. Request a slot and arm its timer once no hold remains. |
| `hand_back_opted_out_pr` | A standalone PR gains `skip_workflow` and `HandBack` allows the actor | Follow [`hand_back_pr`](#ownership-and-holds). |
| `refuse_opted_out_attach` | `attach` comes from a different owner and `skip_workflow` applies | Report `handed_back` to the sender with the opt-out reason. The original owner remains attached. |
| `explain_owned_pr_opt_out` | An owned PR gains `skip_workflow` | Comment once that the issue controls hand-back. |
| `return_to_ready_after_hold` | The last hold clears with no run, in `review` or in `fix` with a new head or no current fix reason | Return to `ready` to judge the current head. |
| `resume_fix_after_hold` | The last hold clears in `fix` with no run, an unchanged fix head, and a reason that still applies and that `FixPR` allows | Relaunch the fix without counting a try. |
| `record_repeat_owner_attach` | The current owner repeats `attach` while `skip_workflow` applies | Record the repeat attach without changing the owner or reporting an end. |

## Ends, reads, and preview

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `report_pr_merged` | A `closed` or `dequeued` event wakes the workflow and the read shows merged | Signal `main` with the merge commit, report `merged` to the owner, and end. |
| `report_pr_closed` | A close wakes the workflow and the read shows closed without a merge | Cancel the run, release the slot, report `closed` with the closer and reason, and end. |
| `close_on_operator_request` | The operator sends `close` and `ClosePR` allows it | Close the PR, then take [`report_pr_closed`](#ends-reads-and-preview) on the read. |
| `reconcile_pr` | The reconcile timer fires | Read and apply missed changes, then count `backstop_fired`. |
| `check_stage_stall` | The stall timer fires at an idle, unchanged stage | Read and act on the first stall. Take a platform fault on a second stall at that stage. |
| `check_unknown_mergeability` | The timer for `mergeable` unknown fires in `review` or `merge` while GitHub still reports unknown | Read and rearm once, then take a wait fault. |
| `fault_empty_pr` | The second wake at a ready, open head finds an empty diff | Take a wait fault. |
| `record_ignored_event` | An [ignored event](#ignored-events) arrives | Record the event and stay in the current stage. |
| `record_preview_result` | The current preview child reports a result for the current head | Record the preview URL and health. |

## Ejection steps

Use each step at most once since the last push from outside the workflow. A
step that launches a fix also needs `FixPR` to allow its reason.

| Cause | Step |
| --- | --- |
| Green CI at the head | Request a new slot without a run. |
| Behind the base or a base conflict | Launch a fix with reason `base`. |
| Runner fault | Rerun CI, then request a slot. |
| Merge-group CI failure | Launch a fix with reason `ejected` and the group's log. |
| Merge-group CI failure after the first ejection fix | Launch that fix with the next model tier. |

## Ignored events

Record wakes with no applicable transition. Ignore merge groups outside
`merge`, stage timers and run results that no longer apply, and preview results
from another child or for another head.

Ignore an operator release while the hold is absent, a denied command or opt-out
hand-back, and approval without the approval hold, at a different head, or
while `MergePR` still withholds permission.
