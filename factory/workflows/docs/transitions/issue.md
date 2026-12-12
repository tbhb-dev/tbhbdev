<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Issue workflow transitions

See [workflow transitions](README.md) for the naming rule and links between machines.

## Starting the issue

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `start_backlog` | Start on an open issue without Ready Readiness | Enter Backlog. Read edges and check the body alongside the shared start effects. |
| `end_closed_at_start` | Start and read a closed issue | Consume the first trigger without applying it. Record the result and end. |
| `start_ready_work` | Start on a Readiness event that sets an open issue to Ready, with the gate passing and `SetReady` allowing the actor | Record the actor's delivery in `ReadyBy` and enter Work. |
| `recheck_ready_at_start` | Start on an open Ready issue without a trusted Readiness event or with a failed or denied gate | Follow [`refine_after_ready_refusal`](#readiness-and-refinement) if the body passes or [`return_to_backlog_after_ready_refusal`](#readiness-and-refinement) if it fails. A missing Readiness event requires a fresh decision. |
| `record_body_findings` | A Backlog edit, type change, comment, or check timer finds a failing body | Record findings and comment when they change. |
| `start_refinement` | A Backlog body check passes | Enter Refinement and launch the run after setting Status In review. |
| `check_body_after_type_change` | The issue type changes in Backlog or Refinement | Record the type and check the body again. |

## Readiness and refinement

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `accept_ready_event` | A Readiness event sets Ready in Backlog or Refinement, with the gate passing and `SetReady` allowing | Cancel refinement if live. Record `ReadyBy` from the event and enter Work. |
| `refine_after_ready_refusal` | Ready appears in Backlog or Refinement but the gate fails, `SetReady` denies, or no Readiness event arrived, and the body is valid | Cancel refinement if live, clear Readiness, comment the reason, set Status In review, and launch refinement with the findings. |
| `accept_refinement_ready` | Refinement returns `ready`, with the gate passing and `SetReady` allowing the run | Set Readiness to Ready and record the run key in `ReadyBy`. Enter Work. |
| `retry_refinement_after_ready_refusal` | Refinement returns `ready` and its gate fails or `SetReady` denies | Retry refinement at most twice with the findings or denial reasons. |
| `hold_for_information` | Refinement returns `needs_info` and `ApplyOutcome` allows | Set the `needs_info` hold and Status Backlog, then comment the question. |
| `hold_for_blockers` | Refinement returns `blocked` and `ApplyOutcome` allows | Set the `blocked` hold and Status Backlog. |
| `close_after_refinement` | Refinement returns `close` and `CloseIssue` allows | Close as not planned or duplicate with the run's reason, signal graph changes, and end. |
| `file_prerequisites` | Refinement returns `file_prerequisites` and `CreateIssues` allows | File the blockers and link them to the issue. Set the `blocked` hold and Status Backlog. |
| `fault_issue_run` | A Refinement or Closure run returns `broken` or spends its attempts | Take a stuck-run fault. |
| `resume_refinement` | Edit, comment, or a new dependency change arrives under a Refinement hold without delivery blockers, and body and blocker checks pass | Record and forward any dependency change, clear the hold, set Status In review, and launch refinement. |
| `return_to_backlog_after_ready_refusal` | Ready appears without a valid event, or the gate fails or `SetReady` denies, and the body fails checks | Cancel refinement if live, clear Readiness, set Status Backlog when leaving Refinement, and comment findings. |
| `record_held_refinement_findings` | Edit or comment arrives under `needs_info` or `blocked` with delivery blockers or a failed body or blocker check | Keep the hold and record findings. Comment if they change. |
| `retry_issue_run` | Refinement or Closure run returns `unmet` or times out before the third attempt | Relaunch the run with the findings. |

## Builds and linked PRs

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `start_build` | Enter Work and `StartBuild` allows | Set Status In progress, assign the build number, start the build, and arm the stall timer. Use attach mode for allowed open PRs saved before Work. |
| `check_closure_after_build` | A build ends without a terminal fault during ordinary Work | Clear the child, record the full result and delivery, enter Closure, set Status In review, and run Closure checks. |
| `check_closure_after_build_fault` | A build ends with a terminal fault during ordinary Work | Follow [`check_closure_after_build`](#builds-and-linked-prs), then take the build's fault and save Closure as the phase to return to. |
| `start_build_for_linked_pr` | `link_pr` arrives in Work between builds and `StartBuild` allows | Set Status In progress and assign a build number. Start the build in attach mode for that PR. |
| `attach_linked_pr_to_build` | `link_pr` arrives in Work with a live build and `StartBuild` allows | Signal the build `attach_pr`. |
| `record_linked_pr` | `link_pr` arrives in Backlog, Refinement, or Closure | Record the link. In Closure, add it to the checks and refresh an assessment that no longer covers the delivery. |
| `record_edit_during_work` | An edit arrives in Work | Record the edit. A live build keeps its Ready revision. |
| `refuse_pr_attach` | `link_pr` arrives in Work and `StartBuild` denies | Record the link and comment once with the reasons. |

## Closure and rework

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `check_closure_after_sub_issues` | A child recheck finds all the sub-issues closed while Work waits for them | Stop waiting, enter Closure, set Status In review, and run Closure checks. |
| `close_after_checks_pass` | Closure checks pass and `CloseIssue` allows | Close as completed. Signal graph changes before ending. |
| `start_rework_after_failed_checks` | Closure checks fail with fewer than three builds used | File a defect if allowed, signal dependents `delivery_failed` with the findings, and start a rework build. |
| `fault_after_failed_checks` | Closure checks fail after the third build | File a defect if allowed and signal dependents as in [`start_rework_after_failed_checks`](#closure-and-rework), then take a delivery failure fault. |
| `launch_closure_run` | Closure checks are ambiguous | Launch the closure run with the check results. |
| `close_after_closure_run` | Closure run returns `close` and `CloseIssue` allows | Take the same steps as [`close_after_checks_pass`](#closure-and-rework). |
| `start_rework_after_closure_run` | Closure run returns `work` with fewer than three builds used | Start a rework build under [`start_build`](#builds-and-linked-prs). |
| `return_to_refinement` | Closure run returns `refine` and `ApplyOutcome` allows | Clear Readiness. Enter Refinement and launch the run. |
| `fault_from_closure_run` | Closure run returns `fault` | Take the fault class named by the run. |
| `fault_rework_limit` | Closure run returns `work` after the third build | Take a delivery failure fault. |

## Sub-issues and assessment

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `split_into_sub_issues` | Refinement or Closure returns `split` and `CreateIssues` allows | Create sub-issues, write and signal graph changes, and enter Work to wait for the children. |
| `launch_assessment` | Passing Closure checks or a `close` result makes `CloseIssue` ask for an independent assessment | Launch the assessment and save the input's delivery digest. |
| `wait_for_sub_issues` | Enter Work as an Epic or Initiative and `StartBuild` denies | Read the sub-issues and wait until the read shows each one closed before entering Closure. |
| `hold_for_sign_off` | Assessment returns `met` for the current delivery digest | Record the evidence and comment the recommendation. Set the `sign_off` hold. |
| `retry_assessment` | Assessment returns `unmet` or times out before the third attempt | Relaunch the assessment with the findings. |
| `reopen_unapproved_initiative` | An Initiative closes as completed and `CloseIssue` denies the closer | Reopen and record the issue. Comment once. Recheck Closure if the delivery digest changed. |
| `refresh_stale_assessment` | Assessment returns `met` for a stale delivery digest | Clear assessment and sign-off and rerun Closure checks. |

## Close, transfer, and hand-back

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `reopen_after_build_pr_close` | A PR opened or attached by a build closes the issue in Work or Closure | Reopen and record the issue. |
| `end_on_issue_close` | The issue closes and no reopen rule applies | Cancel the child and any run, signal graph changes, record, and end. |
| `transfer_issue` | GitHub transfers the issue | Cancel any run. If a build is live, cancel it and wait for its result. Otherwise send `continue_moved_issue` to the new address and end. |
| `end_on_issue_delete` | GitHub deletes the issue | Cancel the child and any run, signal graph changes, and end. |
| `hand_back_issue` | `hand_back` arrives and `HandBack` allows | Cancel any run. If a build is live, signal it and wait for the result. Otherwise transfer ownership to the loop and end. |
| `complete_issue_hand_back` | A build ends while Work is handing it back | Clear the child, save any full result, transfer ownership to the loop, forward to the new address if moved, and end. |
| `restore_moved_issue` | `continue_moved_issue` arrives before restoration or a pending transfer | Cancel any local run and wait for any cancelled local child. Restore state and ownership, merge results by originating workflow ID, keep the highest build counter, and sync edges before continuing the phase. Set Status In review before resumed Closure checks and handle a source fault once. |
| `forward_moved_build_result` | A build ends during transfer with no hand-back pending | Clear the child, save the result and any fault, send `continue_moved_issue` with Closure as the phase, and end. |
| `restore_after_local_child_ends` | A cancelled local child ends with an incoming transfer pending | Save the child's result, restore the incoming state with both histories and the highest build counter, and clear the pending transfer. |

## Graph changes and timers

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `recheck_graph_change` | A dependency or child recheck brings a new change ID outside the special hold and completion paths | Record and forward the change. Outside a hold, restart live refinement or recheck the Work gate. On gate failure, re-enter Refinement if no build is live, otherwise keep the findings for Closure. |
| `sync_issue_edges` | An issue dependency or sub-issue event arrives | Read both edge sets and write the difference. Notify old and new neighbors. Release any delivery hold whose guard now holds. |
| `reconcile_issue` | The reconcile timer fires after an hour | Apply changes from the issue and its edges, plus any new PR links. Check delivery holds and sub-issue completion. Count `backstop_fired`. |
| `fault_issue_stall` | An open phase with no active run, child, or declared wait exceeds its stall budget | Take a platform fault. |
| `resume_after_incident` | `clear_incident` arrives and `ReleaseHold` allows | Clear the hold and reset the cap that caused the fault. Return to the saved phase with any pending checks. |
| `record_ignored_event` | An [ignored event](#ignored-events) arrives | Record the snapshot and stay in the current phase. |
| `hold_for_failed_dependency` | `recheck_dependency` brings a new change ID with reason `delivery_failed` | Record and forward the change as `changed`, cancel issue runs, add the blocker, and hold new builds and runs. A live build continues. |
| `resume_after_blockers_clear` | The read confirms each failed-delivery blocker has closed, disappeared, or lost its link. Any recheck signal brings a new change ID. | Record and forward any signal, then clear the hold. Recheck the ready gate if a blocker closed other than as completed or stopped blocking. Continue with any pending result. |

## Ignored events

Record Status changes, Readiness removal, and GitHub actions that leave the
relevant snapshot fields intact. A repeat open after
start, Ready in Work or Closure, type changes outside Backlog or Refinement,
and a check timer outside Backlog leave the phase intact. Edits and comments
do the same in Closure and in Refinement without a hold. Work records
comments.

Ignore a repeated move after restoration or while restoration waits. Ignore
a repeated hand-back and graph changes with IDs the workflow already saw.
An incident clear without its hold leaves the phase intact, as does a denied
incident clear or hand-back.
Drop obsolete run and child results. A child cancelled for transfer still
reports to [`forward_moved_build_result`](#close-transfer-and-hand-back),
[`complete_issue_hand_back`](#close-transfer-and-hand-back), or
[`restore_after_local_child_ends`](#close-transfer-and-hand-back).
