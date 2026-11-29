---
type: Design Draft
title: Planner and self-improvement loops
description: Scheduled agent loops that fill the Ready queue from a strategy record and turn recurring faults and stale context into scheduled improvement work.
tags: [planner, self-improvement, agents, design]
status: draft
owner: tools
updated: "2026-11-28"
decisions_open: 5
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Planner and self-improvement loops

| Status | Owner | Updated | Needs from tbhb |
| --- | --- | --- | --- |
| Draft | tools | 2026-11-28 | Five decisions, about ten minutes |

## Summary

On 2026-11-28 the build picker found 55 free slots and an empty Ready queue. Draft issues move to Ready when the coordinator promotes them by hand, so planning stops whenever the coordinator does.

This design adds a planner loop and a self-improvement loop, both scheduled agent runs. Each planner run renders a brief from a strategy record and a state snapshot, and a script checks its fixed report before making issues Ready. Memory changes from the second loop arrive as small deltas that a script merges, and recurring faults become problem issues. Changes to briefs, scripts, or gates go through reviewed pull requests.

Self-improvement work gets a target share of pick order, starting at 15 percent. Outcome measures move the share between 5 and 30 percent, and the count of improvement issues never does. tbhb answers five questions about authority.

## Decisions for tbhb

### D1. Adopt both loops, with the strategy record as the only steering input?

- **Recommendation:** yes.
- **Why:** the Ready queue empties whenever one session stops promoting issues by hand. A record plus a checked report lets planning run on a schedule, with an audit trail.
- **If yes:** the plan starts with the strategy record and the planner. The coordinator stops promoting Draft issues once step 4 passes.
- **If no:** the coordinator keeps planning by hand, and the Ready queue starves again whenever it pauses.
- **Reversible:** yes. Turn off both schedules and the coordinator resumes planning by hand, using the same records without a migration.

### D2. May agents create goals?

- **Recommendation:** yes, in the proposed state alone. Each proposal states demand, cost in run-hours, and benefit, and tbhb decides when it leaves the proposed state.
- **Why:** the self-improvement loop sees gaps tbhb might miss. A proposed goal doesn't get capacity until tbhb approves it.
- **If yes:** the planner report's `proposals` list may add proposed goals, and the weekly digest lists them.
- **If no:** agents edit plans under goals tbhb wrote and send gaps to tbhb as digest notes.
- **Reversible:** yes. Remove the proposal type from the report schema.

### D3. Are capacity shares caps or targets?

- **Recommendation:** targets on pick order with spill-over, plus a hard ceiling for self-improvement.
- **Why:** a reserved slot idles when its queue is empty. With a target, unused share flows to other work, and the ceiling stops runaway improvement work.
- **If yes:** when a slot frees, the picker compares each goal's share of run-minutes started in the last 24 hours with its target.
- **If no:** shares become caps, and slots idle whenever a capped goal has nothing Ready.
- **Reversible:** yes. It's one rule in the picker.

### D4. Do goals sit at plan level or one level higher?

- **Recommendation:** one level higher. A goal states an outcome, and plans are its children.
- **Why:** a goal lasts longer than its plans, as a FitSM portfolio entry lasts longer than its projects. Plan-level goals would churn the record with each new plan.
- **If yes:** each goal lists plan ids, and the planner may add or close plans under agent-owned goals.
- **If no:** each plan becomes a goal, and tbhb ranks every plan.
- **Reversible:** yes, by splitting each goal into one entry per plan.

### D5. Which trust tiers apply to context edits?

- **Recommendation:** start with two tiers. Any run may flag a record, and the self-improvement run may edit agent-owned records through checked deltas. Files that every run loads change by reviewed pull request until the edit tier has a clean month.
- **Why:** the tiers adapt the license levels of Knowledge-Centered Service (KCS). A wrong edit to always-loaded context reaches every run at once.
- **If yes:** the apply script refuses deltas to always-loaded files and opens a pull request for them instead.
- **If no:** the loop edits always-loaded files through deltas too, guarded by the shrink limits alone.
- **Reversible:** yes. The loop specification defines the tier list.

## Already decided

tools made these reversible choices on 2026-11-28 from the research inputs. [Appendix B](B-alternatives.md) lists the options not taken.

- The self-improvement share starts at 15 percent, with a 5 percent floor and a 30 percent ceiling ([allocation](#allocation)).
- Measured launch rate and planner lead time set the Ready floor, and the count of free slots doesn't ([appendix D](D-planner-loop.md#ready-floor)).
- Models never rewrite a whole memory or note file. A script merges deltas instead ([appendix E](E-self-improvement-loop.md#change-classes)).
- Decisions and links go in plain files with typed front matter, and the design doesn't add a graph database ([appendix E](E-self-improvement-loop.md#decision-records)).

## Proposal

The design adds these components:

| Component | What it decides or records | Who changes it |
| --- | --- | --- |
| Strategy record | Goals, ranks, shares, horizons, and bounds | tbhb. Agents change agent-owned fields within bounds, or propose |
| Planner loop | Making issues Ready, issue edits, and planning decisions | A scheduled planner run, checked and applied by the planner apply script |
| Self-improvement loop | Memory deltas, problem issues, and known-error records | A scheduled run, checked and applied by its own apply script |
| Decision records | Why each automated change happened | Both apply scripts write them, and nothing rewrites them |
| Loop specifications | Triggers, inputs, outputs, and measures per loop | tbhb approves changes through a reviewed pull request |

Roles follow the FitSM pattern of one accountable owner and a separate day-to-day manager:

- **tbhb** is accountable for both loops. tbhb approves operator goals, shares, bounds, and loop specifications, and may stop either loop at any time.
- **tools** builds and operates both loops, the apply scripts, and the measures.
- **The planner run** manages the Ready queue.
- **The self-improvement run** looks after context and faults.
- **A review run** that didn't make the change reviews each pull request from either loop.
- **The build picker** applies the share rule when a slot frees.

Neither loop can edit a check that judges it. Review templates, the replay set, and the apply script checks change through a separate pull request with a different maker and reviewer. The same path applies to error budget definitions and the allocation rule.

## How it works

### Strategy record

A YAML file in a git repository that tbhb controls, with one entry per goal. [Appendix C](C-strategy-record.md) gives the full schema and the field authority table. Each goal has these fields:

- `owner` (operator or agent), `state` (proposed, active, paused, or retired), and `rank`
- `capacity` as a share or a work-in-progress limit, plus a `horizon` date
- `plans`, a `done` measure with target and source, and `constraints`

On an agent-owned goal, agents may edit the plans and condition fields and move the horizon within the record's bounds. They may also pause it. Other changes, and every change to an operator goal, go into the planner report as proposals. The apply script opens each one as a pull request against the record, and tbhb decides whether it merges ([appendix C](C-strategy-record.md#agent-proposals)).

### Planner loop

A planner run starts when Ready drops under its floor or the strategy record changes. A closed blocker, a merged plan, or the hourly backstop starts one too. Runs don't overlap and start at least 15 minutes apart, except on starvation.

Little's law over measured rates sets the floor, and a cap limits Ready wait to 4 hours ([appendix D](D-planner-loop.md#ready-floor)).

The brief template renders active goals and bounds, a state snapshot, the share inputs, and the last report's apply result. It also adds a precedent list of active decisions in scope. The snapshot includes status counts per plan, each `not_ready` reason, blocker chains, recent build failures, and quota by model class ([appendix D](D-planner-loop.md#brief-inputs)).

The run returns one JSON report. It lists issues to make Ready, issue edits, decisions, proposals, and a reuse trace. Before any write, the apply script runs its checks in order: schema and freshness first, then ready criteria and queue caps. Authority, the share ceiling, content scans, and decision evidence come after those. One failure rejects the whole report ([appendix D](D-planner-loop.md#apply-checks)).

### Self-improvement loop

Besides a daily pass, the loop starts when a fault class crosses its threshold or a run flags a record. A merge that changes a script or its specification starts it too, as do a context size breach and a fast burn on a loop error budget.

It applies changes along these paths ([appendix E](E-self-improvement-loop.md#change-classes)):

- **By itself**, memory and note edits as itemized `add`, `update`, and `retire` deltas. A run may apply at most 10, and every delta cites evidence. The script refuses a pass that shrinks a file by more than 20 percent or retires more than 10 entries. Retired entries move to an archive.
- **By reviewed pull request**, brief templates, scripts, runbooks, harness settings, and any delta set over the shrink limits.
- **Never in its own pull request**, a check that judges the loop.

Before adoption, a brief or harness change passes deterministic gates, then a targeted replay of past runs, then a 3-hour canary on one lane ([appendix E](E-self-improvement-loop.md#evaluation-before-adoption)). Each replay reports the result on the target fault and on related faults, plus the change on held-out items.

Recurring faults follow a fault-class path. Events group by end code, normalized last error line, and stage. A class seen 3 times in 24 hours, or burning over 20 percent of a loop's error budget, opens one problem issue. The loop then writes a known-error record for briefs to cite. It closes the class after 24 hours with no recurrence ([appendix E](E-self-improvement-loop.md#fault-class-path)).

Each automated change writes a decision record with `supersedes` and `superseded_by` links. One change writes both directions ([appendix E](E-self-improvement-loop.md#decision-records)).

### Allocation

The self-improvement share is a target on pick order, and it doesn't reserve slots. When a slot frees, the picker compares the improvement share of run-minutes started in the last 24 hours with the target. Below target, it takes a Ready improvement issue. Otherwise it takes other work, so slots don't idle.

Each planner run recomputes the target from outcome measures alone and records it as a decision. Design choices set each step and threshold in this list:

- Start from the base, 15 percent.
- Add 5 points for each of the loop SLOs that spent its 7-day budget.
- Add 5 points if the repeat-fault share exceeds its target.
- Add 5 points if always-loaded context exceeds its size budget.
- Subtract 5 points when the loop SLOs have all been within budget for 7 days.
- Clamp the result between 5 and 30 percent. Rework share over 50 percent for 7 days sends the target to 30.

Loop SLOs are service level targets in Site Reliability Engineering (SRE) terms. The count of open improvement issues never enters the rule. During a fast burn on one fault class, the planner limits new Ready work to that class plus P0 and security work. Minutes lost to causes outside tbhb-dev, such as a provider outage, don't count, and each exemption becomes a decision.

The base is 15 percent because both published figures, at 20 percent, measure human cleanup time. Here the memory deltas run in the loop's own run, outside picked builds. A 10 percent base sits one step over the floor, which leaves it unable to drop when the loops run well. [Appendix B](B-alternatives.md#starting-share) keeps 10 and 20 percent as alternatives.

### Measures

The console and the Grafana dashboard show these measures ([appendix F](F-measures.md)):

- **Loop SLOs** for the Ready floor and run yield, pull request open-to-merge, CI red-to-green, and rework share.
- **Drift measures** for the Ready depth in hours of work and plan progress against horizon. They also track share spent against target, repeat-fault share, and always-loaded context size.
- **Trends** for activity counts such as issues filed or memories pruned, with no target.

## Risks and unknowns

| Risk or unknown | Effect if it goes wrong | What handles it | Evidence |
| --- | --- | --- | --- |
| A planner report makes the wrong issues Ready | Builds run on stale or blocked work | Apply checks, freshness hashes, and the 4-hour wait cap | New |
| The self-improvement loop games its own measures | Measures report success while faults recur | Gates outside what the loop may edit, and no targets on activity counts | Existing, the Darwin Gödel Machine and reward-hacking reports |
| Memory deltas erode useful context | Runs lose rules and fail more often | Shrink limits, an archive, and helpful and harmful counts | Existing, the context-collapse result from context engineering research |
| A brief change helps one run type and hurts another | Yield drops on unrelated runs | Held-out replay items and the canary revert | Existing, the study of generic prompt additions |
| The 15 percent base is wrong | Improvement work starves, or feature work slows | Outcome steps, floor, ceiling, and a review after two weeks | Unverified, a design choice |
| The launch rate nears zero during starvation | The floor computes too low | Fall back to the peak hourly rate of the last 7 days | New |
| A full replay costs from 80 to 200 runs | Brief changes wait on cost | Replay 5 items first, and replay affected run types alone | Existing, the shadow-run paper |
| Nobody has measured the planner's lead time yet | The floor misses demand | Assume 1 hour until a week of data exists | Unverified |

## Plan

| Step | What lands | Done when | Owner |
| --- | --- | --- | --- |
| 1 | Strategy record file, its schema, and the operator-field check in its repository | The check rejects a test commit that changes an operator-only field without tbhb's approval | tools |
| 2 | Ready-floor sample and share counters sent to the metrics store | The dashboard shows Ready hours and share spent for one day | tools |
| 3 | Planner brief template, report schema, and apply script with its checks | The apply script rejects each malformed fixture report and applies a valid one in a dry run | tools |
| 4 | Planner schedule and triggers live | Ready stays at or over its floor for 7 days without a hand move | tools |
| 5 | Picker share rule | Over 24 hours with improvement work Ready, the pick log shows improvement share within 5 points of target | tools |
| 6 | Self-improvement apply script with delta merge, shrink limits, and archive | A fixture pass that shrinks a file by 25 percent turns into a pull request | tools |
| 7 | Fault-class register and problem-issue path | A replayed fault burst opens exactly one problem issue | tools |
| 8 | Replay set of 20 past runs from real faults, maintained by tools | A no-op brief change replays with no held-out drop | tools |
| 9 | Self-improvement schedule live, and the weekly digest | The first digest lists measures, problems, and proposals | tools |

### Later

[Appendix G](G-deferred.md) lists the work left out of the first version, and why.

## Appendices

- [A. Evidence](A-evidence.md): the published sources behind each claim, labeled proven, existing, new, or unverified.
- [B. Alternatives](B-alternatives.md): the options not taken, including the other starting shares.
- [C. Strategy record](C-strategy-record.md): the schema and authority table, plus the proposal path.
- [D. Planner loop](D-planner-loop.md): triggers, Ready floor, brief inputs, report schema, and apply checks.
- [E. Self-improvement loop](E-self-improvement-loop.md): change classes, evaluation, the fault-class path, and decision records.
- [F. Measures](F-measures.md): loop SLOs and drift measures, plus counts shown as trends.
- [G. Deferred](G-deferred.md): the work left out of the first version.
