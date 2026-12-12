<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Build workflow transitions

See [workflow transitions](README.md) for the naming rule and links between machines.

## Start and author runs

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `start_author_run` | Start with reason `first` or `rework` | Enter `author`, launch the author run on the build branch, and arm both timers. |
| `start_attach_build` | Start with reason `attach` | Enter `prs`, attach the supplied PRs with maker `unknown`, and arm both timers. |
| `attach_author_pr` | Author run returns `met` with a PR | Enter `prs`, attach the PR with its maker, and mark it ready at the recorded head. |
| `record_work_already_on_main` | Author run returns `met` with evidence the work is on `main` | Record the evidence. End with empty delivery if no PR is tracked, otherwise enter `prs` and check for completion. |
| `retry_author_run` | Author run returns `unmet` before the third attempt | Relaunch from the branch head with the findings. |
| `fault_author_run` | Author run returns `broken` or its third attempt returns `unmet` | End with a stuck-run fault and the run IDs. |

## PR attachment and results

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `attach_opened_pr` | Build-branch PR opens before hand-back | Read and attach the PR if untracked, with the maker for its branch. |
| `record_pr_merge` | A tracked PR reports `merged` | Record the merge commit and advance parts and build completion. |
| `record_pr_close` | A tracked PR reports `closed` outside a build-initiated split close | Record the part as undelivered with the close reason, then advance parts and build completion. |
| `attach_linked_pr` | `attach_pr` arrives before hand-back | Attach and track the PR with maker `unknown`. |
| `fault_from_pr` | A tracked PR reports `fault` | End with the PR's fault class and evidence. |
| `record_pr_hand_back` | A tracked PR reports `handed_back` | Record the PR as open and undelivered with the hand-back reason, then advance build completion. |

## Split requests and sizing

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `start_sizing_run` | A tracked source PR needs a split in `prs`, with no active plan or hand-back | Enter `split`, record the PR under sizing, and launch the sizing run with its size facts. |
| `fault_nested_split` | A part needs a split before hand-back | End with a delivery failure. |
| `launch_split_parts` | Sizing yields at most six parts and `SplitPR` allows | Enter `prs`, record the plan and its source, start parts with no prerequisites from `main`, and leave the other parts pending. |
| `fault_sizing_run` | Sizing returns `unmet` or `broken`, or yields more than six parts | End with a delivery failure. |
| `post_size_override` | Sizing yields an override for the exact head and `OverrideSizeLimit` allows | Post the override and return to `prs`. A queued split may start next. |
| `detach_pr_on_split_denial` | Sizing yields at most six parts and `SplitPR` denies | Detach the source PR and record it as open and undelivered with the denial reasons. Advance parts and check for another split or build completion. |
| `queue_split_request` | A tracked source PR not already under sizing or queued needs a split while an author run, sizing run, or plan is active | Add it to the split queue. |

## Split part results

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `retired_release_waiting_parts` | Retired | [`record_pr_merge`](#pr-attachment-and-results) now releases waiting parts through [part progression](#part-progression). |
| `retired_finish_after_pr_ends` | Retired | [Part progression](#part-progression) now checks whether the updated state can end the build. |
| `attach_part_pr` | Part author run returns `met` with a PR | Attach with its maker and mark it ready if it has no prerequisites. Advance part progression and check whether to close the source PR. |
| `retry_part_run` | Part author run returns `unmet` before the third attempt | Relaunch the part with the findings. |
| `record_split_pr_close` | A tracked PR reports `closed` after the build closed it for a split | Record the end as `split`, then advance parts and build completion. |
| `record_part_undelivered` | Part author run returns `broken` or its third attempt returns `unmet` | Record the part as undelivered with the run IDs, then advance parts and build completion. |
| `record_part_already_on_main` | Part author run returns `met` with commit and check evidence on `main` | Record the part as merged at that commit without a PR, then advance parts and build completion. |

## Reconcile and hand-back

| Transition | Trigger and guard | Result |
| --- | --- | --- |
| `reconcile_prs` | Reconcile timer fires | Read build-branch PRs and tracked PRs without an end. Attach missing PRs unless handing back, then advance parts and build completion. |
| `fault_build_stall` | Two days pass since the last run end or PR change with no run live | End with a platform fault. |
| `hand_back_prs` | `hand_back` arrives | Cancel runs, record pending or running parts as undelivered, and empty the split queue. Signal still-attached PRs and wait for their end reports. |
| `cancel_build` | Parent cancels | Cancel runs, detach tracked PRs, and return `cancelled` with delivery so far. |
| `record_ignored_event` | An [ignored event](#ignored-events) arrives | Record the event and stay in the current stage. |
| `record_unattached_pr_on_hand_back` | An open, attach, or reconcile finds an untracked PR during hand-back | Record it once as open and undelivered with the hand-back reason. The loop keeps ownership. |

## Part progression

Record each triggering event before testing the updated state. Outside hand-back,
start pending parts once every prerequisite has a PR or has merged. Mark a part
ready once its author run succeeds and all prerequisites merge. Propagate an
undelivered prerequisite to its dependents and detach their PRs.

Once no part of the active plan is pending or running, close its source PR if
any part has a PR or has merged. Otherwise detach the source PR and record it
as undelivered. Once parts and source PR reach their final disposition, the
next queued split may use [`start_sizing_run`](#split-requests-and-sizing).

End in `prs` once runs, the active plan, and the split queue are empty, no part
is pending or running, and each tracked PR has ended or is undelivered. During
hand-back, wait for an actual end report from each PR the build signaled.

## Ignored events

Ignore unrelated GitHub events and results from obsolete attempts. Ignore
duplicate split requests, duplicate end reports, and split or end reports
from untracked PRs. During hand-back, also ignore split requests, repeated
hand-back signals, and opens or attaches for already tracked PRs.
