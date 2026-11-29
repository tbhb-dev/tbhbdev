# Fault table for the semconv fault type enum

Public in full by the operator's decision of 2026-11-29. Copy to `lib/semconv/tests/fixtures/fault-table.md` on tbhbdev main (a data-only PR), then the build issue reads it from its checkout.

Columns: `Trigger` is the model trigger id and name. `Sev` I/W/E/F means info/warn/error/fatal. `Det` is the detector: `wat` watcher, `pl` pr_loop, `lau` launcher, `rh` run_host, `hk` hook, `ci` ci, `rev` review, `gh` github; `wat (metric)` and `Grafana alert` are `alert`. `Response` is none, retry, wait, relaunch, `triage:<kind>` (triage), `esc:model` (escalate_model), `esc:op` (escalate_operator) or stop; when a row lists two, the first is `tbhb.fault.response`. The Detection column is context only and never goes into registry files. Gap rows have no trigger id and get `model_gap: true`.

### Fault types from model triggers (90)

#### Pickup and sandbox (25)

| tbhb.fault.type | Trigger | Sev | Det | Response | Span | Extra attributes | Detection |
|---|---|---|---|---|---|---|---|
| `pickup.issue_ambiguous` | pickup.3.1 Ambiguous issue | W | wat | stop (issue back to not ready) | `pick build` | `tbhb.issue.id` | missing. Gap D. The definition-of-ready check is the nearest. |
| `sandbox.provider_unavailable` | sandbox.1.1.2.1 Preferred provider unavailable | W | lau | retry (rotation) | `launch {role}` | `gen_ai.request.model`, `gen_ai.provider.name` | diverges: launch exit 3 "model out", and the provider-limit text read at run end |
| `sandbox.isolation_weaker` | sandbox.1.1.3.1 Only weaker isolation available | W | lau | none (runs unsandboxed by decision) | `launch {role}` | `tbhb.agent.profile` | diverges. Runs are unsandboxed by a recorded decision, so it is recorded, not refused. |
| `sandbox.placement_credential_reach` | sandbox.1.1.4.1 Placement reaches disallowed credentials or data | F | lau | stop, esc:op | `choose_host` | `host.name` | filed. Gap D. |
| `sandbox.capacity_wait_rising` | sandbox.1.1.5.1 Capacity wait trending toward Q | W | wat (metric) | none (alert) | none (metric alert on `tbhb.launch.refusals`) | `tbhb.refusal.code` | diverges. Gap D until the alert. |
| `sandbox.capacity_exhausted` | sandbox.1.1.5.2 No capacity within Q | W | lau, rh | wait (next sweep) | `choose_host` | `tbhb.refusal.code`, `tbhb.agent.reason`, `tbhb.launch.hosts_tried` | diverges: launch exit 3, launch-core exit 1, rc 200 |
| `sandbox.lost` | sandbox.1.1.6.1 Sandbox lost mid-round | E | wat | triage:build_lost | `triage build_lost` | `tbhb.run.id` | live: NO-RECORD, build-lost triage, `round_lost` |
| `sandbox.name_collision` | sandbox.1.2 Name collision | W | lau | retry (new suffix) | `launch {role}` | `tbhb.run.id` | missing. Gap D. Run names carry 4 random hex digits. |
| `sandbox.config_from_branch` | sandbox.2.1.1 Config resolved from the PR branch | F | rh | stop | `run.prepare` | none | missing. Gap D. |
| `sandbox.capability_over_profile` | sandbox.2.3.1 Capability exceeds profile | E | lau | stop | `launch {role}` | `tbhb.agent.profile` | missing. Gap D. |
| `sandbox.credential_over_scoped` | sandbox.2.4.1 Over-scoped credential | F | rh | stop, esc:op | `run.prepare` | none | filed. Gap D. |
| `sandbox.hooks_tampered` | sandbox.4.1 Hooks missing or modified | E | rh | stop | `run.prepare` | `tbhb.hook.name` | missing. Gap D. |
| `sandbox.write_outside` | sandbox.5.1.1 Write outside sandbox | E | rh | stop | `run.execute` | none | diverges (unsandboxed). Gap D. |
| `sandbox.read_outside` | sandbox.5.2.1 Read outside allowed paths | E | rh | stop | `run.execute` | none | diverges. Gap D. |
| `sandbox.exec_disallowed` | sandbox.5.3.1 Disallowed executable or escalation | E | rh, hk | stop | `execute_tool` / `hook` | `gen_ai.tool.name` | diverges. Guard refusals are the nearest. |
| `sandbox.process_outlived` | sandbox.5.4.1 Process outlives the round | W | rh | stop (reap) | `invoke_agent` | none | filed. bazel-reaper covers Bazel only. |
| `sandbox.egress_direct` | sandbox.5.5.1.1 Direct connection attempt | E | rh | stop | `run.execute` | none | diverges. Gap D. |
| `sandbox.egress_unlisted` | sandbox.5.5.2.1 Egress to an unlisted destination | E | rh | stop | `run.execute` | none | diverges. Gap D. Egress is open by decision. |
| `sandbox.egress_policy_violation` | sandbox.5.5.4.1 Request outside policy | E | rh | stop | `run.execute` | none | diverges. Gap D. |
| `sandbox.token_out_of_round` | sandbox.5.5.5.1 Token used outside its round | F | rh | stop, esc:op | `run.execute` | none | diverges. Gap D. |
| `sandbox.agent_credential` | sandbox.5.5.6.1 Agent-supplied credential on a request | F | rh | stop, esc:op | `run.execute` | none | diverges. Gap D. |
| `sandbox.proxy_unavailable` | sandbox.5.5.8.1 Proxy unavailable | W | rh | retry | `run.prepare` | none | diverges (no proxy) |
| `sandbox.egress_anomaly` | sandbox.5.5.9.1.1 Egress payload anomaly | E | rh | stop | `run.execute` | none | missing. Gap D. |
| `sandbox.policy_drift` | sandbox.5.5.10.1 Policy drift | W | rh | esc:op | `run.prepare` | none | missing. Gap D. |
| `sandbox.secret_found` | sandbox.5.8.1 Secret found in the sandbox | F | rh, hk | stop, esc:op | `hook` / `run.publish` | `tbhb.hook.name` | diverges: gitleaks at commit and push |

#### Sandbox escalation and author (29)

| tbhb.fault.type | Trigger | Sev | Det | Response | Span | Extra attributes | Detection |
|---|---|---|---|---|---|---|---|
| `sandbox.denied_attempts` | sandbox.5.9.1 Denied attempts in a round | W | hk | none (count) | `hook` | `tbhb.hook.name` | filed: the run-observability issue `guard-refusals-carry-their-rule-name` |
| `sandbox.round_escalated` | sandbox.8.1 Round escalated | E | wat | esc:op | `triage {kind}` | `tbhb.triage.kind`, `tbhb.triage.attempt` | built: triage exit 4, escalations.txt |
| `author.prepush_hook_failed` | author.1.2.1.1 Pre-push hook fails | W | hk, rh | retry (the agent fixes it) | `hook pre_push_guard` | `tbhb.hook.name`, `process.exit.code` | missing as a type. Today it surfaces as rc 9 "push failed". |
| `author.push_protection` | author.1.2.1.2 Push protection | F | gh | stop, esc:op | `git push` | `tbhb.push.result=protected` | filed: GitHub push protection |
| `author.commit_hook_autofixed` | author.1.2.1.3.1.1 Hook autofix | I | hk | none | `hook` | `tbhb.hook.name` | missing |
| `author.commit_hook_failed` | author.1.2.1.3.1.2 Hook fails | W | hk | retry | `hook` | `tbhb.hook.name`, `process.exit.code` | missing |
| `author.secret_staged` | author.1.2.1.3.1.3 Secret in staged files | F | hk | stop, esc:op | `hook gitleaks` | `tbhb.hook.name` | missing as a type. gitleaks runs. |
| `author.commit_message_invalid` | author.1.2.1.3.1.4 Commit message invalid | W | hk | retry | `hook commit_msg` | none | missing |
| `author.edit_loop_stuck` | author.1.2.1.3.1.5.1.2.1 Edit loop stuck | E | rh, wat | stop | `invoke_agent` | `tbhb.run.role` | missing. Proxies: rc 124 (time limit) and SLOW (over 90 min). |
| `author.ci_red_main_broken` | author.1.2.1.4.1 Red because main is broken | W | pl | wait | `advance` | `vcs.ref.base.revision` | missing in v39. The v47 main pass is the nearest detector. |
| `author.ci_flaky` | author.1.2.1.4.2 Flaky or infra failure | W | ci | retry (rerun) | `ci wait` | `cicd.pipeline.result` | filed: ci-fix exit 4 |
| `author.base_conflict` | author.1.2.1.4.3.3.1 Conflict with base | W | pl | relaunch (merge-main) | `advance` | `vcs.ref.head.revision` | live: mergeable CONFLICTING, an mm run |
| `author.ci_red_fix_available` | author.1.2.2.1 Red on head_i with extensions left | W | pl | relaunch (CI fix) | `advance` | `tbhb.pr.ci_fixes` | diverges |
| `author.run_superseded` | author.1.2.2.2 Run for a superseded head still going | I | pl | stop (run) | `advance` | `tbhb.run.id` | diverges: SUPERSEDED in the history |
| `author.ci_wait_timeout` | author.1.2.2.3 Wait reaches T, CI still running | W | pl | esc:model | `ci wait` | `cicd.pipeline.result=timeout` | diverges: CI_PENDING_MINUTES=45 leads to NEEDS-MODEL |
| `author.ci_fix_budget_spent` | author.1.2.2.4 Red on the last allowed push | E | pl | esc:model | `advance` | `tbhb.pr.ci_fixes` | live: NEEDS-MODEL |
| `author.guard_config_touched` | author.1.3.3 Hook or detector config touched | E | rev | esc:model (heavier review) | `review round` | none | diverges. Gap D. |
| `author.tests_removed` | author.1.3.4 Tests deleted or skipped | E | rev | esc:model | `review round` | none | diverges. Gap D. |
| `author.ci_red` | author.2.3.1 CI finished red, no active round | W | pl | relaunch (CI fix) | `ci wait` | `cicd.pipeline.result=failure` | live |
| `author.ci_result_superseded` | author.2.3.2 Result for a superseded sha | I | pl | none | `ci wait` | `vcs.ref.head.revision` | live |
| `author.ci_duration_rising` | author.2.4 CI duration trending toward T | W | wat (metric) | none (alert) | none | `vcs.repository.name` | missing. Gap D until the alert on `tbhb.pr.ci.wait.duration`. |
| `author.pr_pending_stuck` | author.2.5.1 PR stuck pending | W | pl | esc:model | `advance` | `tbhb.loop.state.key=unknown_n` | filed. v42 UNKNOWN_PASSES=6 is the detector. |
| `author.ci_fix_rounds_exceeded` | author.2.6.1 Too many CI fix rounds | E | pl | esc:model | `advance` | `tbhb.pr.ci_fixes` | live: MAX_CI_FIXES=2 |
| `author.round_ended_red` | author.2.7 Round exited red_after_X | W | wat | triage:build_failed | `triage build_failed` | `tbhb.run.id`, `process.exit.code` | missing in the model report. The build-failed triage is a partial detector. |
| `fix.head_moved` | fix.2.1 Head moved since F was raised | I | pl | relaunch | `advance` | `vcs.ref.head.revision` | live |
| `fix.push_rejected` | fix.4.1 Push rejected | W | rh | retry | `git push` | `tbhb.push.result` (rejected, moved) | missing as a type: rc 9 and rc 12 |
| `fix.finding_not_reproduced` | fix.4.3.1.1.1.1 Finding not reproduced | W | rh | esc:model | `invoke_agent` | none | missing. Gap D. |
| `fix.no_progress` | fix.4.3.2.1 No progress across edit iterations | W | rh | stop | `invoke_agent` | none | missing. Gap D. |
| `fix.loop_stuck` | fix.4.3.2.2 Fix loop stuck | E | rh | stop | `invoke_agent` | none | missing. rc 124 is the proxy for fix-role runs. |

#### Fix, content, review, queue and watch (36)

| tbhb.fault.type | Trigger | Sev | Det | Response | Span | Extra attributes | Detection |
|---|---|---|---|---|---|---|---|
| `fix.out_of_scope` | fix.5.1 Fix outside finding scope | W | rev | relaunch (review) | `review round` | none | missing. Gap D. |
| `fix.test_modified` | fix.6.1 Acceptance or repro test modified | E | rev | esc:model | `review round` | none | missing. Gap D. |
| `fix.history_rewritten` | fix.7.1 History rewritten | E | rh, gh | stop | `git push` | `tbhb.push.result` | missing. Force-with-lease is allowed on PR branches by rule, so only base-history rewrites count. |
| `content.schema_invalid` | content.1.1.1.1 Schema violation | W | lau | retry (fix the brief) | `brief_check` | `tbhb.brief.rule` (f3, f7) | missing in the model report. brief-check F3 and F7 detect it for briefs. |
| `content.text_over_limit` | content.1.1.2.1 Free text over limit | W | lau | retry | `brief_check` | `tbhb.text.length` | missing |
| `content.reference_dangling` | content.1.1.3.1 Dangling or wrong reference | W | lau | retry | `brief_check` | none | missing. Gap D. |
| `content.claim_unevidenced` | content.1.1.4.1 Claim without evidence | W | hk | none (warn) | `hook state_guard` | none | diverges: state-guard warns |
| `content.secret` | content.1.1.5.1 Secret in content | F | lau, hk | stop | `brief_check` / `hook gitleaks` | `tbhb.brief.rule=f8_secret_reference` | missing in the model report. brief-check F8 and the gitleaks text path detect it. |
| `content.invalid_after_retry` | content.3.1 Content still invalid | E | lau | esc:model | `brief_check` | `tbhb.brief.rule` | missing |
| `review.tier_raised` | review.1.1.5.1 Fix raised the class | W | pl | relaunch (re-review at tier) | `advance` | `tbhb.pr.tier` | missing. Gap D. |
| `review.bot_approval_tier` | review.1.2.2 Bot approval on a head that isn't tier 0 | F | pl | stop (no merge) | `advance` | `tbhb.pr.tier` | filed. Gap D. |
| `review.same_model_fallback_rising` | review.1.3.1.1 Same-model fallback rate rising | W | wat (metric) | none (alert) | none | `gen_ai.request.model` | diverges |
| `review.reviewer_model_unavailable` | review.1.3.1.2 Different model unavailable | W | lau | wait | `launch review` | `gen_ai.request.model` | live: launch-core exit 64, reviewer equals builder |
| `review.head_moved` | review.1.3.2.1.2.1.1 Head moved during a round | I | pl | relaunch | `review round` | `vcs.ref.head.revision` | live: SUPERSEDED |
| `review.pr_idle` | review.1.3.2.1.2.2.1 PR idle with nothing to do | W | wat | triage:wait | `sweep` | `vcs.change.id` | filed in the report. v47 has the idle watchdog (2 h) and STALL_MINUTES=30. |
| `review.orchestrator_stalled` | review.1.3.2.1.2.3.1 Orchestrator heartbeat or timers stalled | E | Grafana alert | esc:op | none (an absence alert on `tbhb.loop.pass`) | none | filed. Gap D: today nothing outside the watcher sees it stop. A later issue adds the alert. |
| `review.platform_api_failed` | review.1.3.2.1.2.4.1 Platform API failing | W | pl, wat | retry | `advance` / `sweep` | `tbhb.loop.pass` | missing as a type. A gh failure shows as FAULT advance. |
| `review.escalation_unacknowledged` | review.1.3.2.1.2.5.1 Escalation unacknowledged | E | wat | esc:op | `sweep` | `tbhb.fault.type` of the original | filed. loop-events has `escalate` and `ack`, and nothing compares them. Gap D. |
| `review.input_commit_mismatch` | review.1.3.2.1.2.7.1.2.1 Input commit mismatch | W | pl | relaunch (discard verdict) | `review round` | `vcs.ref.head.revision` | live |
| `review.reviewer_wrote` | review.1.3.2.1.2.7.1.4 Reviewer wrote to the sandbox | E | rh | relaunch (discard verdict) | `invoke_agent` | none | missing. Gap D. |
| `review.impact_unread` | review.1.3.2.1.2.7.4.2.1 Impact set unread | W | rev | relaunch | `review round` | none | missing. Gap D. |
| `review.reopen_rate_rising` | review.1.3.2.1.2.7.5.1 Reopen rate rising across PRs | W | wat (metric) | none (alert) | none | `vcs.repository.name` | missing. Gap D. |
| `review.finding_reopened` | review.1.3.2.1.2.7.5.2 Finding reopened | W | rev | relaunch | `review round` | `tbhb.review.round` | missing. Gap D. |
| `review.report_stale` | review.1.3.2.1.2.7.9.1.1 Report stale | W | pl | relaunch | `review round` | `vcs.ref.head.revision` | missing |
| `review.head_changed_after_approval` | review.1.3.2.2 Head changed after approval | W | pl | relaunch (re-review) | `advance` | `vcs.ref.head.revision` | live |
| `review.not_converging` | review.2.1 Findings not converging | E | pl | esc:model | `advance` | `tbhb.review.round` | missing. Gap D. |
| `review.budget_burn_rising` | review.2.2 Budget burning faster than findings close | W | wat (metric) | none (alert) | none | none | missing. Gap D. |
| `review.rounds_exceeded` | review.2.3 Budget exceeded | E | pl | esc:model | `advance` | `tbhb.review.rounds` | live: MAX_ROUNDS=3 leads to NEEDS-MODEL |
| `queue.conflict` | queue.3.1.1.1.1 Conflict at queue position | W | pl | relaunch (merge-main) | `merge queue` | none | live |
| `queue.ejected_flake` | queue.4.1 Ejected, flake | W | pl | retry (requeue) | `merge queue` | `tbhb.pr.ejections` | filed |
| `queue.ejected_failure` | queue.4.2 Ejected, real failure | W | pl | relaunch (CI fix) | `merge queue` | `tbhb.pr.ejections` | live |
| `queue.flake_rate_rising` | queue.5.1 Flake rate rising | W | wat (metric) | none (alert) | none | `vcs.repository.name` | missing. Gap D. |
| `queue.wait_rising` | queue.5.2 Queue wait outrunning main | W | wat (metric) | none (alert) | none | `vcs.repository.name` | missing. Gap D. |
| `queue.ejected_repeatedly` | queue.5.3 Repeated ejection | E | pl | esc:model | `merge queue` | `tbhb.pr.ejections` | missing in the report. v42 EJECT_CAP=3 detects it. |
| `watch.main_broken` | watch.1.1 Main broken | E | wat | triage:main_broken | `sweep` | `vcs.repository.name`, `vcs.ref.base.revision` | missing in the report (v38). v47's main pass and `github_main_red` detect it. |
| `watch.sandbox_orphaned` | watch.3.1 Orphaned sandbox | W | wat | stop (clean) | `sweep` | `tbhb.run.id` | filed. Gap D. `agent clean` is manual. |

### Fault types from current signals with no trigger: model gaps (18)

Each of these is a signal the loop acts on today that the model has no trigger for. Each is a candidate trigger for the model's next revision. The model's home is `docs/models/pr-loop/`.

| tbhb.fault.type | Current signal | Sev | Det | Response | Span | Extra attributes |
|---|---|---|---|---|---|---|
| `run.no_commit` | rc 6 NO_COMMIT, "no new commit: the build required one" | E if `expects_commit` is true; not a fault if false | rh | triage:build_failed | `invoke_agent` | `tbhb.run.role`, `tbhb.run.expects_commit` |
| `launch.contract_mismatch` | A run launched with an output contract its role can't meet: the triage `--expect-commit` case | E | lau | stop (fix the launcher) | `launch {role}` | `tbhb.run.role`, `tbhb.run.expects_commit` |
| `review.verdict_missing` | rc 10 NO_REVIEW: the review run posted no review | E | rh | relaunch (review) | `invoke_agent` | `tbhb.run.id` |
| `author.pr_not_opened` | rc 11 NO_PR, and the build-lost triage when the branch has no PR | E | rh, wat | triage:build_lost | `pr create` | `vcs.ref.head.name` |
| `run.terminated` | rc 143, SIGTERM (3 in the 24 h to 23:40Z) | W | rh | triage:build_lost | `invoke_agent` | `process.exit.code` |
| `run.harness_failed` | Any other nonzero harness exit | E | rh | triage:build_failed | `invoke_agent` | `process.exit.code`, `tbhb.agent.harness` |
| `launch.duplicate_run` | launch exit 3 "twin run", and the duplicate tier0 build seen 23:35Z | W | lau, wat | stop | `launch {role}` | `tbhb.issue.id` |
| `launch.usage` | launch exit 64 or launch-core exit 64 (usage, unknown model, unreadable brief) | E | lau | esc:op (coordinator bug) | `launch {role}` | `tbhb.refusal.code=usage` |
| `content.brief_forbidden_git_op` | brief-check F1 (branch create or switch) and F6 (merge without `--no-commit`) | W | lau | retry (fix the brief) | `brief_check` | `tbhb.brief.rule` |
| `loop.launch_refused_twice` | pr-loop REFUSE_STOP=2: two launcher refusals at one head | E | pl | esc:model | `advance` | `tbhb.loop.state.key=no_host` |
| `loop.lock_gated` | pr-loop LOCK_FILES gate: a PR touching a lock file waits | I | pl | wait | `advance` | none |
| `loop.merge_main_gate_timeout` | MM_GATE_MAX_MINUTES=90 and POST_MM_HOLD_MINUTES=90 | W | pl | esc:model | `merge_main` | `tbhb.run.id` |
| `loop.branch_behind` | dependency-bot PR behind main: STALE_BEHIND=5, BEHIND_PASSES=3, rebase request | I | pl | retry (ask the bot) | `advance` | `tbhb.loop.state.key=behind_n` |
| `loop.advance_failed` | watcher `handle_adv` got an unknown result (FAULT wake) | E | wat | esc:op | `advance` | none |
| `loop.spawn_failed` | triage exit 1, SPAWN-FAILED wake | E | wat | esc:op | `triage {kind}` | `tbhb.triage.kind` |
| `loop.event_write_failed` | EV-FAILED | E | wat | esc:op | `sweep` | none |
| `loop.plan_drift` | PLAN-SYNC audit (a), (b), (c) | W | wat | esc:op | `sweep` | the three counts |
| `loop.watcher_self` | the WATCHER-ALREADY-RUNNING, NOT-EXECUTABLE and SYNC wakes, and the telemetry spool going stale (wake kind `telemetry_spool_stale`) | E | wat | esc:op | `sweep` | `tbhb.wake.kind` |
