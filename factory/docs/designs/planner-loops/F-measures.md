---
type: Design Appendix
title: Planner loop measures
description: The first loop SLOs, the drift measures, and the counts shown as trends alone, for the console and the dashboard.
tags: [measures, planner, self-improvement, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Measures

Back to [the design](README.md).

Targets go on outcomes and stay off activities. Knowledge-Centered Service (KCS) warns that people game easy-to-count activities, so those appear as trends alone ([appendix A](A-evidence.md#knowledge-and-service-management)). The strategy record stores every target, and the loop specifications point to it.

## Loop SLOs

Loop SLOs are service level targets in Site Reliability Engineering (SRE) terms. Each one divides good events by all events over a rolling 7-day window, with a 6-hour fast window. Its error budget is 1 minus the target. First targets start at or slightly looser than the measured baseline, as the SRE workbook advises, so the budgets don't all burn on day one.

| Measure | Good events over all events | Source | Ready to enforce |
| --- | --- | --- | --- |
| Ready floor | 5-minute samples with Ready hours at or over the floor, over all samples | Ready sample | After step 2 of the plan |
| Run yield | Accepted non-review runs that published their work or ended as a planned no-op, over accepted runs | Run end records | Now |
| Pull request open-to-merge | Pull requests merged within the target time, over all pull requests that closed | GitHub | After one week of baseline |
| CI red-to-green | Failing pull request heads followed within 2 hours by a head whose checks passed, over failing heads | GitHub checks | Now |
| Rework share | Run-minutes in fix, CI-fix, rescue, relaunch, and hand repair, over non-review run-minutes. Lower is better | Run index | Now |

A launch-acceptance target waits for a counter, because today refusals appear in logs alone.

A fast burn means a 6-hour burn rate of 6 or more, the SRE paging threshold. It raises a console fault and starts a self-improvement fault pass. A slow burn waits for the daily pass. The 7-day window, the 6-hour window, and the 2-hour limit for CI are design choices.

## Drift measures

| Measure | What it shows | Source |
| --- | --- | --- |
| Ready depth in hours of work | Whether the planner fills the queue | Issue states and estimated hours |
| Plan progress against horizon | Whether goals move on time | Strategy record and issue states |
| Share spent against target, per goal and for self-improvement | Drift from the strategy record | Run index, by the goal of each issue |
| Repeat-fault share | How often faults recur after a known error exists | Faults matched to known-error records at filing |
| Time from first fault to known error | How fast the slow loop reacts | Problem record timestamps |
| Always-loaded context size against budget | Context waste | Byte and line counts of the index and loaded files |
| Improvement effect | Whether merged improvements help | Target fixed, related fixed, and held-out change, then the fault class rate after merge |
| Proposal acceptance | Whether agent proposals help tbhb | Share of proposals tbhb merges |

When an improvement issue merges and its fault class doesn't drop within a day, the issue reopens. A merged pull request alone doesn't count as a win.

## Trends alone

These get charts with no target. The allocation rule ignores them:

- issues filed
- records pruned, merged, or archived
- runs launched
- flags raised

The dashboard also charts how records move between states. A loop whose records stop moving is stuck, even when its activity counts look busy.

## Where they appear

- **Console** shows Ready depth against the floor and the error budget left for each target. It also shows the current self-improvement target with its inputs, plus open proposals.
- **Dashboard** charts each measure in this appendix over 7 and 30 days, plus the trend counts.
- **Weekly digest** follows the FitSM basic service report. It gives an overview and measures against targets. Then it lists problems opened and closed, proposals awaiting tbhb, and the changes coming next week, in that order.
