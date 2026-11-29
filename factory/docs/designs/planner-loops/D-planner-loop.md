---
type: Design Appendix
title: Planner loop
description: The planner loop's triggers, Ready floor, brief template inputs, report schema, and the checks its apply script runs before it writes.
tags: [planner, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Planner loop

Back to [the design](README.md).

The planner loop fills the Ready queue from the strategy record. Each planner run reads a rendered brief and returns a fixed report. Then a script checks the report and applies it, the pattern the triage run uses today.

## Triggers

| Trigger | Source | Notes |
| --- | --- | --- |
| Ready under its floor | The 5-minute Ready sample | The starvation trigger. It may start a run at any time |
| A blocker closes | Issue events | Starts a run when an issue it blocked is Draft |
| A plan merges | Pull request merge events on plan files | |
| The strategy record changes | Commits to the record | |
| Hourly backstop | Scheduler | Catches missed events |

One planner run happens at a time. Runs start at least 15 minutes apart, except for the starvation trigger. Both numbers are design choices.

## Ready floor

Little's law, `L = λW`, gives the rule. It's exact over any measurement window that starts and ends empty ([appendix A](A-evidence.md#flow-and-queues)), and its terms map onto measured rates:

- `λ` counts accepted build launches per hour over the trailing 6 hours. After a starved window, use the peak hourly accepted rate of the last 7 days.
- `H` is the mean build length in hours.
- `Lp` is the planner's own lead time, from trigger to issues Ready, assumed to be 1 hour until a week of data exists.
- `E` counts slots that accept work: free slots or slots passing admission, whichever is fewer.

The queue limits:

- **Floor in issues** equals `λ × (Lp + backstop interval)`, and at least `E`. The floor in hours of work multiplies that by `H`.
- **Target** doubles the floor, up to the cap.
- **Cap** keeps Ready wait (`Ready ÷ λ`) at or under 4 hours. Past that point, Ready issues go stale against main.
- **Review gate** stops new Ready work while open pull requests exceed 4 hours of merge throughput. This follows the subordinate step of the Theory of Constraints.

Take one recent day of runs as a worked example. At `λ = 16` per hour and `Lp = 1` hour, the floor comes to 32 issues. `E = 55` lifts it to 55, and wait comes to about 3.4 hours, inside the cap. The cap stops the target at 64 issues, far short of 110.

Never compute the floor from free slots over build length: 55 slots over a 6-minute build gives about 550 an hour, far more than any real launch rate. Design choices set the multiplier 2, the 4-hour cap, and both windows.

## Brief inputs

A template renders the brief, and the run log records the template version and its hash. The inputs:

| Input | From |
| --- | --- |
| Active and proposed goals with ranks, shares, horizons, constraints, and bounds | Strategy record at a named commit |
| Status counts per plan, and each `not_ready` reason | Issue store |
| Blocker chains of each Draft issue under an active plan | Issue store |
| Recent build failures, grouped by fault class | Run index and the fault-class register |
| Quota by model class | Metrics from the capacity exporter |
| Ready floor, target, cap, and the four rate terms | The Ready sample and run index |
| Share spent against target, per goal and for self-improvement | Run index |
| Self-improvement target and its inputs | Error budget state and the context size measure |
| Precedent list of active decisions in scope, newest in each supersession chain | Decision records, by scripted query |
| Open known-error records for Draft issues | Known-error records |
| Last planner report and its apply result | Apply log |

The snapshot comes with a hash. The report must echo it, and the apply script refuses a report built on an older snapshot.

## Report schema

The report is one JSON file, because models overwrite JSON state less often than Markdown ([appendix A](A-evidence.md#harness-practice)).

```json
{
  "schema_version": 1,
  "run_id": "uuid",
  "strategy_record_commit": "sha",
  "snapshot_sha256": "hex",
  "make_ready": [
    {"issue_id": "uuid", "objective_id": "uuid", "kind": "feature",
     "estimated_hours": 0.4, "reason": "text"}
  ],
  "issue_edits": [
    {"issue_id": "uuid", "field": "blocked_by", "from": [], "to": ["uuid"],
     "reason": "text"}
  ],
  "decisions": [
    {"question": "text", "options": ["text"], "outcome": "text", "rule": "id",
     "evidence": ["id or run id"], "supersedes": ["id"], "undo": "text"}
  ],
  "proposals": [
    {"target": "objective id or bounds key", "field": "rank", "to": 2,
     "demand": "text", "cost_run_hours": 4, "benefit": "text",
     "evidence": ["id"]}
  ],
  "self_improvement_target": {"percent": 15, "inputs": {}},
  "reuse_trace": {"used": ["record id"], "flags": [{"id": "record id", "flag": "wrong"}]}
}
```

The `kind` field takes `feature` or `improvement`. An issue edit may change `blocked_by`, `depends_on`, labels, priority within a goal, or the plan link. It may never change acceptance criteria or the issue body. The reuse trace lists the context records the run read, and it flags wrong or missing ones for the self-improvement loop.

## Apply checks

The apply script runs each check before it writes anything. One failure rejects the whole report and logs the reason. FitSM treats a missed or malformed report as a fault. The rejection counts as a planner fault too.

1. **Schema.** The report parses, and the script knows its `schema_version`.
2. **Freshness.** `strategy_record_commit` and `snapshot_sha256` match current state. The script rejects a stale report and the trigger starts a new run.
3. **Once only.** The `run_id` hasn't applied before.
4. **Ready criteria.** Each `make_ready` issue exists in Draft with no open blocker and passes the importer check. It also has acceptance criteria, a Touches line, and a verification section.
5. **Goal.** Each issue belongs to an active goal. The work-in-progress limit and constraints of that goal still hold after the change.
6. **Queue limits.** Ready after the change stays at or under the cap, and the review gate is open.
7. **Share.** Improvement issues in Ready use at most the ceiling share of Ready hours. The reported target matches the rule's value from the same inputs.
8. **Authority.** Issue edits change allowed fields alone. Proposals pass the authority table in [appendix C](C-strategy-record.md#field-authority).
9. **Content.** Each text field passes the shared content scans that issue creation runs.
10. **Decisions.** Each decision cites at least one evidence id. Each `supersedes` id resolves to an active decision. A departure from a precedent in the brief needs a `supersedes` link or a stated exception.

Once the checks pass, the script writes the changes, one `JSONL` line per action, and the decision records. It then sends the report's measures to the metrics store.
