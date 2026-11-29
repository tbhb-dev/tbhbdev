---
type: Design Appendix
title: Planner and self-improvement loops alternatives
description: The options considered for the planner and self-improvement loops and not taken, with the reason for each.
tags: [alternatives, planner, self-improvement, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Alternatives

Back to [the design](README.md).

## Starting share

The research reports disagree on the starting share for self-improvement work. This design takes 15 percent ([allocation](README.md#allocation)).

| Option | Floor and ceiling | Source | Why this design passed on it |
| --- | --- | --- | --- |
| 10 percent base, plus 1 point per point of fault rate over 5 percent | 5 and 30 percent | The harness research recommendations | It moves on a raw fault rate instead of error budgets. A base one step over the floor can't fall when the loops run well |
| 15 percent base | 5 and 30 percent | The Knowledge-Centered Service (KCS) and FitSM report | Taken |
| 20 percent base, plus 10 points for each spent error budget among the loop SLOs | 10 and 50 percent | The Site Reliability Engineering (SRE) report, citing a product management essay and a published harness write-up | Both 20 percent figures measure human cleanup time, while here the memory deltas run in the loop's own run. A 50 percent ceiling could halve feature work in a bad week |

If the first two weeks show the share pinned at the ceiling, or never spent, tbhb resets the base in the strategy record. That's a one-field change.

## Allocation

- **Reserved slots.** A fixed count of slots for improvement work. Those slots idle whenever no improvement issue is Ready.
- **Caps.** The share as an upper limit alone. Slots idle for the same reason, though the ceiling keeps the protection a cap gives.
- **Share driven by the improvement backlog.** The loop could raise its own budget by filing more issues. KCS warns against targets on activity counts.
- **The SRE binary freeze.** This stops all other changes when a budget runs out. A full freeze also stops the planner from making the fixing work Ready. The design keeps a freeze scoped to one fault class during a fast burn.
- **A raw fault-rate input.** Error budgets already exempt causes outside tbhb-dev, and a raw rate doesn't.

## Ready floor

- **Free slots over build length.** 55 slots over a 6-minute build gives about 550 launches an hour, far more than the real rate.
- **A fixed issue count.** It ignores launch rate and build length.
- **Leaving the queue uncapped.** Ready issues go stale against main after about 4 hours.

## Strategy record

- **Agents create active goals.** An agent could direct capacity before tbhb sees the goal.
- **Goals at plan level.** The record would churn with each new plan, as D4 explains.
- **A database or issue tracker as the record.** Git already gives history, review, and rollback.

## Self-improvement changes

- **Whole-file memory rewrites by a model.** Agentic Context Engineering (ACE) reports a full rewrite that cut a context of 18,282 tokens to 122.
- **Direct edits to brief templates.** Generic prompt additions hurt other run types.
- **The loop changing its own gates in its own pull request.** The Darwin Gödel Machine removed its own hallucination markers, and a reward-hacking study saw evaluators patched to pass.
- **A canary lasting one to two weeks.** Vendor guidance for this pace cites no evidence, and the loop changes by the hour. The design uses 3 hours.
- **Monthly incident review.** It's too slow for the rate of change here. The design uses a daily rollup and a weekly review.

## Decision records and links

- **A graph database for precedent.** Published benchmarks don't show a graph beating files plus search for decision lookup. One memory vendor also dropped graph memory from its open source release.
- **Wiki links by slug.** A slug breaks on rename, and a `UUIDv7` id doesn't.
- **OpenTelemetry spans as the decision record.** Spans record what ran, without the reason a run had permission. Each span can include the decision id instead.
