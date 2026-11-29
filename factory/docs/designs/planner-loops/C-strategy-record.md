---
type: Design Appendix
title: Strategy record
description: The schema of the strategy record, the fields only tbhb may change, and the path an agent uses to propose a change.
tags: [planner, strategy, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Strategy record

Back to [the design](README.md).

The strategy record is the only steering input to both loops. It adapts the FitSM service portfolio, where each entry has an owner, a lifecycle state, and proposal criteria ([appendix A](A-evidence.md#planning-and-records)). The issue calls each entry an `objective`. This design says goal in prose and keeps `objectives` as the YAML key.

## Storage

One YAML file in a git repository that tbhb controls. Git gives it history, review, and rollback without a database. A check in that repository guards each change, described under [enforcement](#enforcement).

## Schema

```yaml
schema_version: 1
updated: "2026-11-28"
bounds:                        # operator-only
  self_improvement:
    base: 15                   # percent of run-minutes, a design choice
    floor: 5
    ceiling: 30
    step: 5
  ready:
    wait_cap_hours: 4          # Little's law cap, a design choice
    backstop_minutes: 60
  agent_objectives:
    max_horizon_days: 14       # two-week target condition, a design choice
    max_share: 20              # percent across all agent-owned objectives
  proposal_lapse_days: 14
objectives:
  - id: 01a2...                # UUIDv7, never changes
    title: Ready queue never starves
    owner: operator            # operator | agent
    state: active              # proposed | active | paused | retired
    rank: 1                    # unique among active objectives
    capacity:
      share: 30                # percent target, or
      # wip_limit: 4           # open issues at once
    horizon: "2026-12-12"
    plans: [01b3..., 01c4...]  # plan ids, the objective's children
    done:
      measure: ready_floor_slo
      target: ">= 0.95 over 7 days"
      source: metrics store
    constraints:
      - repos: [tbhb-dev/tbhbdev]
      - no_touch: [credentials, network policy]
    current_condition: Ready at 0 with 55 free slots on 2026-11-28
    target_condition: Ready over its floor for 7 days
    obstacle: only the coordinator promotes Draft issues
    proposal:                  # present only while proposed
      demand: runs affected and minutes lost per week
      cost_run_hours: 12
      benefit: fewer idle slots
      evidence: [run ids, decision ids]
```

The `current_condition`, `target_condition`, and `obstacle` fields come from the Toyota improvement practice that the Lean Enterprise Institute documents, with a two-week horizon. Agent-owned goals must fill them in. For operator goals they're optional.

## States

| State | Gets capacity | Who moves it in | Who moves it out |
| --- | --- | --- | --- |
| proposed | No | An agent proposal, or tbhb | tbhb alone |
| active | Yes | tbhb | tbhb, to any state. An agent may pause its own agent-owned goal |
| paused | No | tbhb, or an agent for its own agent-owned goal | tbhb |
| retired | No | tbhb | Nobody. A new goal supersedes it |

When tbhb doesn't answer a proposed goal within `proposal_lapse_days`, the proposal lapses. Git history still shows it.

## Field authority

| Field | Operator goal | Agent goal |
| --- | --- | --- |
| `bounds`, every key | tbhb alone | tbhb alone |
| `owner`, `rank`, and `capacity` | tbhb alone | tbhb alone, within `max_share` |
| `state` out of proposed, into active, or into retired | tbhb alone | tbhb alone |
| `state` into paused | tbhb alone | The agent may pause it |
| `done` and `constraints` | tbhb alone | The agent may tighten a constraint and may never loosen one |
| `horizon` | tbhb alone | The agent, up to `max_horizon_days` out |
| `plans` | tbhb alone | The agent may add or close plans |
| Condition and obstacle fields | tbhb alone | The agent |

Even inside its authority, an agent change writes a decision record. That record gives the goal, the field, the old and new values, and the evidence ([appendix E](E-self-improvement-loop.md#decision-records)).

## Agent proposals

1. A planner or self-improvement run adds the change to its report's `proposals` list. Each entry states the goal or bound and the field and the new value. It also gives demand, cost in run-hours, benefit, and evidence, as FitSM's proposal criteria ask.
2. The apply script checks the entry against the schema and the authority table. A change the agent may make itself applies at once. The script opens a pull request against the strategy record for anything else, labeled as a proposal.
3. A new goal enters the record in the proposed state in that same pull request. It doesn't get capacity before tbhb merges it.
4. The weekly digest lists open proposals. tbhb merges, edits, or closes each one, and the record's history shows the answer.

## Enforcement

A check in the record's repository compares each change with its parent commit. It fails in these cases:

- An operator-only field changed, and the commit lacks tbhb's approval.
- An agent-owned field moved outside its bounds.
- The file breaks the schema.
- Active goals share a rank, or their shares sum to more than 100 percent.

The planner apply script repeats the authority check before it writes. A malformed record can't steer a run.
