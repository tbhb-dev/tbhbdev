<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Legacy transition names

Look up an old identifier by workflow. Each workflow had its own numbering.

| Legacy ID | Issue | Build | PR |
| --- | --- | --- | --- |
| `T0` | [`start_backlog`](issue.md#starting-the-issue) | [`start_author_run`](build.md#start-and-author-runs) | [`start_owned_pr`](pr.md#start-and-readiness) |
| `T1` | [`end_closed_at_start`](issue.md#starting-the-issue) | [`start_attach_build`](build.md#start-and-author-runs) | [`start_standalone_pr`](pr.md#start-and-readiness) |
| `T2` | [`start_ready_work`](issue.md#starting-the-issue) | [`attach_author_pr`](build.md#start-and-author-runs) | [`leave_standalone_pr_with_loop`](pr.md#start-and-readiness) |
| `T3` | [`recheck_ready_at_start`](issue.md#starting-the-issue) | [`record_work_already_on_main`](build.md#start-and-author-runs) | [`wait_for_ready_pr`](pr.md#start-and-readiness) |
| `T4` | [`record_body_findings`](issue.md#starting-the-issue) | [`retry_author_run`](build.md#start-and-author-runs) | [`hold_for_split`](pr.md#start-and-readiness) |
| `T5` | [`start_refinement`](issue.md#starting-the-issue) | [`fault_author_run`](build.md#start-and-author-runs) | [`launch_review`](pr.md#start-and-readiness) |
| `T6` | [`accept_ready_event`](issue.md#readiness-and-refinement) | [`attach_opened_pr`](build.md#pr-attachment-and-results) | [`launch_ci_fix`](pr.md#fix-runs) |
| `T7` | [`refine_after_ready_refusal`](issue.md#readiness-and-refinement) | [`record_pr_merge`](build.md#pr-attachment-and-results) | [`request_slot_after_review`](pr.md#review-results) |
| `T8` | [`accept_refinement_ready`](issue.md#readiness-and-refinement) | [`retired_release_waiting_parts`](build.md#split-part-results) | [`wait_for_ci_after_review`](pr.md#review-results) |
| `T9` | [`retry_refinement_after_ready_refusal`](issue.md#readiness-and-refinement) | [`record_pr_close`](build.md#pr-attachment-and-results) | [`request_slot_after_ci`](pr.md#review-results) |
| `T10` | [`hold_for_information`](issue.md#readiness-and-refinement) | [`retired_finish_after_pr_ends`](build.md#split-part-results) | [`launch_findings_fix`](pr.md#review-results) |
| `T11` | [`hold_for_blockers`](issue.md#readiness-and-refinement) | [`start_sizing_run`](build.md#split-requests-and-sizing) | [`fault_review_round_limit`](pr.md#review-results) |
| `T12` | [`split_into_sub_issues`](issue.md#sub-issues-and-assessment) | [`fault_nested_split`](build.md#split-requests-and-sizing) | [`retry_review_without_verdict`](pr.md#review-results) |
| `T13` | [`close_after_refinement`](issue.md#readiness-and-refinement) | [`launch_split_parts`](build.md#split-requests-and-sizing) | [`fault_review_without_verdict`](pr.md#review-results) |
| `T14` | [`file_prerequisites`](issue.md#readiness-and-refinement) | [`fault_sizing_run`](build.md#split-requests-and-sizing) | [`recheck_fixed_head`](pr.md#fix-runs) |
| `T15` | [`fault_issue_run`](issue.md#readiness-and-refinement) | [`attach_part_pr`](build.md#split-part-results) | [`carry_approval_after_base_merge`](pr.md#fix-runs) |
| `T16` | [`resume_refinement`](issue.md#readiness-and-refinement) | [`retry_part_run`](build.md#split-part-results) | [`resume_stage_without_push`](pr.md#fix-runs) |
| `T17` | [`start_build`](issue.md#builds-and-linked-prs) | [`attach_linked_pr`](build.md#pr-attachment-and-results) | [`retry_fix_run`](pr.md#fix-runs) |
| `T18` | [`check_closure_after_build`](issue.md#builds-and-linked-prs) | [`reconcile_prs`](build.md#reconcile-and-hand-back) | [`fault_fix_run`](pr.md#fix-runs) |
| `T19` | [`check_closure_after_build_fault`](issue.md#builds-and-linked-prs) | [`fault_build_stall`](build.md#reconcile-and-hand-back) | [`fault_ci_fix_limit`](pr.md#fix-runs) |
| `T20` | [`start_build_for_linked_pr`](issue.md#builds-and-linked-prs) | [`hand_back_prs`](build.md#reconcile-and-hand-back) | [`enqueue_with_slot`](pr.md#merge-and-slots) |
| `T21` | [`attach_linked_pr_to_build`](issue.md#builds-and-linked-prs) | [`cancel_build`](build.md#reconcile-and-hand-back) | [`report_pr_merged`](pr.md#ends-reads-and-preview) |
| `T22` | [`record_linked_pr`](issue.md#builds-and-linked-prs) | [`fault_from_pr`](build.md#pr-attachment-and-results) | [`recover_from_ejection`](pr.md#merge-and-slots) |
| `T23` | [`record_edit_during_work`](issue.md#builds-and-linked-prs) | [`record_ignored_event`](build.md#reconcile-and-hand-back) | [`fault_ejection_limit`](pr.md#merge-and-slots) |
| `T24` | [`check_closure_after_sub_issues`](issue.md#closure-and-rework) | [`post_size_override`](build.md#split-requests-and-sizing) | [`expire_slot_request`](pr.md#merge-and-slots) |
| `T25` | [`close_after_checks_pass`](issue.md#closure-and-rework) | [`record_split_pr_close`](build.md#split-part-results) | [`hand_back_pr`](pr.md#ownership-and-holds) |
| `T26` | [`start_rework_after_failed_checks`](issue.md#closure-and-rework) | [`detach_pr_on_split_denial`](build.md#split-requests-and-sizing) | [`detach_owner`](pr.md#ownership-and-holds) |
| `T27` | [`fault_after_failed_checks`](issue.md#closure-and-rework) | [`record_part_undelivered`](build.md#split-part-results) | [`attach_owner`](pr.md#ownership-and-holds) |
| `T28` | [`launch_closure_run`](issue.md#closure-and-rework) | [`queue_split_request`](build.md#split-requests-and-sizing) | [`release_refused_enqueue`](pr.md#merge-and-slots) |
| `T29` | [`close_after_closure_run`](issue.md#closure-and-rework) | [`record_pr_hand_back`](build.md#pr-attachment-and-results) | [`record_head_during_fix`](pr.md#fix-runs) |
| `T30` | [`start_rework_after_closure_run`](issue.md#closure-and-rework) | [`record_part_already_on_main`](build.md#split-part-results) | [`invalidate_review_on_push`](pr.md#review-results) |
| `T31` | [`return_to_refinement`](issue.md#closure-and-rework) | [`record_unattached_pr_on_hand_back`](build.md#reconcile-and-hand-back) | [`record_push_in_ready`](pr.md#start-and-readiness) |
| `T32` | [`fault_from_closure_run`](issue.md#closure-and-rework) |  | [`report_pr_closed`](pr.md#ends-reads-and-preview) |
| `T33` | [`launch_assessment`](issue.md#sub-issues-and-assessment) |  | [`link_standalone_pr_to_issue`](pr.md#ownership-and-holds) |
| `T34` | [`reopen_after_build_pr_close`](issue.md#close-transfer-and-hand-back) |  | [`clear_split_hold`](pr.md#ownership-and-holds) |
| `T35` | [`end_on_issue_close`](issue.md#close-transfer-and-hand-back) |  | [`resume_after_incident`](pr.md#ownership-and-holds) |
| `T36` | [`transfer_issue`](issue.md#close-transfer-and-hand-back) |  | [`hold_for_operator`](pr.md#ownership-and-holds) |
| `T37` | [`end_on_issue_delete`](issue.md#close-transfer-and-hand-back) |  | [`release_operator_hold`](pr.md#ownership-and-holds) |
| `T38` | [`hand_back_issue`](issue.md#close-transfer-and-hand-back) |  | [`close_on_operator_request`](pr.md#ends-reads-and-preview) |
| `T39` | [`check_body_after_type_change`](issue.md#starting-the-issue) |  | [`reconcile_pr`](pr.md#ends-reads-and-preview) |
| `T40` | [`recheck_graph_change`](issue.md#graph-changes-and-timers) |  | [`check_stage_stall`](pr.md#ends-reads-and-preview) |
| `T41` | [`sync_issue_edges`](issue.md#graph-changes-and-timers) |  | [`check_unknown_mergeability`](pr.md#ends-reads-and-preview) |
| `T42` | [`reconcile_issue`](issue.md#graph-changes-and-timers) |  | [`fault_empty_pr`](pr.md#ends-reads-and-preview) |
| `T43` | [`fault_issue_stall`](issue.md#graph-changes-and-timers) |  | [`launch_base_only_fix`](pr.md#fix-runs) |
| `T44` | [`resume_after_incident`](issue.md#graph-changes-and-timers) |  | [`record_merge_group`](pr.md#merge-and-slots) |
| `T45` | [`record_ignored_event`](issue.md#graph-changes-and-timers) |  | [`record_ignored_event`](pr.md#ends-reads-and-preview) |
| `T46` | [`wait_for_sub_issues`](issue.md#sub-issues-and-assessment) |  | [`release_stale_grant`](pr.md#merge-and-slots) |
| `T47` | [`refuse_pr_attach`](issue.md#builds-and-linked-prs) |  | [`check_queue_wait`](pr.md#merge-and-slots) |
| `T48` | [`fault_rework_limit`](issue.md#closure-and-rework) |  | [`approve_tier_zero`](pr.md#start-and-readiness) |
| `T49` | [`hold_for_sign_off`](issue.md#sub-issues-and-assessment) |  | [`request_approval_after_review`](pr.md#review-results) |
| `T50` | [`retry_assessment`](issue.md#sub-issues-and-assessment) |  | [`accept_merge_approval`](pr.md#ownership-and-holds) |
| `T51` | [`reopen_unapproved_initiative`](issue.md#sub-issues-and-assessment) |  | [`refuse_opted_out_start`](pr.md#start-and-readiness) |
| `T52` | [`complete_issue_hand_back`](issue.md#close-transfer-and-hand-back) |  | [`retired_review_new_head_directly`](pr.md#fix-runs) |
| `T53` | [`hold_for_failed_dependency`](issue.md#graph-changes-and-timers) |  | [`request_available_slot`](pr.md#merge-and-slots) |
| `T54` | [`resume_after_blockers_clear`](issue.md#graph-changes-and-timers) |  | [`hand_back_opted_out_pr`](pr.md#ownership-and-holds) |
| `T55` | [`restore_moved_issue`](issue.md#close-transfer-and-hand-back) |  | [`request_approval_in_merge`](pr.md#merge-and-slots) |
| `T56` | [`return_to_backlog_after_ready_refusal`](issue.md#readiness-and-refinement) |  | [`refuse_opted_out_attach`](pr.md#ownership-and-holds) |
| `T57` | [`record_held_refinement_findings`](issue.md#readiness-and-refinement) |  | [`explain_owned_pr_opt_out`](pr.md#ownership-and-holds) |
| `T58` | [`retry_issue_run`](issue.md#readiness-and-refinement) |  | [`return_to_ready_after_hold`](pr.md#ownership-and-holds) |
| `T59` | [`forward_moved_build_result`](issue.md#close-transfer-and-hand-back) |  | [`resume_fix_after_hold`](pr.md#ownership-and-holds) |
| `T60` | [`refresh_stale_assessment`](issue.md#sub-issues-and-assessment) |  | [`record_preview_result`](pr.md#ends-reads-and-preview) |
| `T61` | [`restore_after_local_child_ends`](issue.md#close-transfer-and-hand-back) |  | [`record_repeat_owner_attach`](pr.md#ownership-and-holds) |
