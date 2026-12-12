<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Workflow transitions

Each [issue](issue.md), [build](build.md), and [PR](pr.md) transition has
a short `snake_case` name. Use that name in code, fixtures, and design
references. Each decision event uses the name as its row ID
(`issue_decided`, `build_decided`, and `pr_decided`). Names are unique within
each workflow. See the [legacy mapping](legacy-names.md) for older references.

## Signals and child workflows

| From | Signal or result | Receiving transitions |
| --- | --- | --- |
| Issue | Start build | [`start_author_run`](build.md#start-and-author-runs), [`start_attach_build`](build.md#start-and-author-runs) |
| Issue | `attach_pr` | [`attach_linked_pr`](build.md#pr-attachment-and-results), [`record_unattached_pr_on_hand_back`](build.md#reconcile-and-hand-back) |
| Issue | `hand_back` or child cancellation | [`hand_back_prs`](build.md#reconcile-and-hand-back), [`cancel_build`](build.md#reconcile-and-hand-back) |
| Build | Child result | [`check_closure_after_build`](issue.md#builds-and-linked-prs), [`check_closure_after_build_fault`](issue.md#builds-and-linked-prs), [`complete_issue_hand_back`](issue.md#close-transfer-and-hand-back), [`forward_moved_build_result`](issue.md#close-transfer-and-hand-back), [`restore_after_local_child_ends`](issue.md#close-transfer-and-hand-back) |
| Build | `attach` | [`start_owned_pr`](pr.md#start-and-readiness), [`attach_owner`](pr.md#ownership-and-holds), [`refuse_opted_out_start`](pr.md#start-and-readiness), [`refuse_opted_out_attach`](pr.md#ownership-and-holds), [`record_repeat_owner_attach`](pr.md#ownership-and-holds) |
| Build | `hand_back` or `detach` | [`hand_back_pr`](pr.md#ownership-and-holds), [`detach_owner`](pr.md#ownership-and-holds) |
| PR | `report_pr_end` | [`record_pr_merge`](build.md#pr-attachment-and-results), [`record_pr_close`](build.md#pr-attachment-and-results), [`fault_from_pr`](build.md#pr-attachment-and-results), [`record_split_pr_close`](build.md#split-part-results), [`record_pr_hand_back`](build.md#pr-attachment-and-results) |
| PR | `needs_split` | [`start_sizing_run`](build.md#split-requests-and-sizing), [`fault_nested_split`](build.md#split-requests-and-sizing), [`queue_split_request`](build.md#split-requests-and-sizing) |
| PR | `link_pr` | [`start_build_for_linked_pr`](issue.md#builds-and-linked-prs), [`attach_linked_pr_to_build`](issue.md#builds-and-linked-prs), [`record_linked_pr`](issue.md#builds-and-linked-prs), [`refuse_pr_attach`](issue.md#builds-and-linked-prs) |
| Issue | `recheck_dependency` or `recheck_child` | [`resume_refinement`](issue.md#readiness-and-refinement), [`check_closure_after_sub_issues`](issue.md#closure-and-rework), [`recheck_graph_change`](issue.md#graph-changes-and-timers), [`hold_for_failed_dependency`](issue.md#graph-changes-and-timers), [`resume_after_blockers_clear`](issue.md#graph-changes-and-timers) |
| Issue | `continue_moved_issue` | [`restore_moved_issue`](issue.md#close-transfer-and-hand-back) |
