---
type: Design Appendix
title: Self-improvement loop
description: What the self-improvement loop may change by itself or through review, plus its evaluation stages, fault-class path, and decision records.
tags: [self-improvement, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Self-improvement loop

Back to [the design](README.md).

Knowledge-Centered Service (KCS) and FitSM both split work into a fast loop that handles cases and a slow loop that studies them and changes the rules ([appendix A](A-evidence.md#knowledge-and-service-management)). Builds and the planner form the fast loop. This loop is the slow one, and it starves unless each run leaves a trace. The planner report includes a reuse trace, and the end record of every run has the same field.

## Triggers

| Trigger | What the run does |
| --- | --- |
| Daily pass | Curates records that runs loaded in the last day and merges duplicates into the oldest. Checks size budgets |
| A fault class crosses its threshold | Opens or updates the problem issue for that class |
| A run flags a record as wrong or missing | Queues that record for a delta |
| A merge changes a script or its specification | Compares the two that day, and opens an issue on a difference |
| Always-loaded context over its size budget | Moves unused entries out of the index at once |
| Fast burn on a loop error budget | Starts a fault pass at once |
| Weekly | Reviews the fault-class register and sends the operator digest |

## Change classes

| Change | Path | Limits |
| --- | --- | --- |
| Memory and note entries: add, update, or retire | Itemized deltas the apply script merges | At most 10 deltas per run. A pass may shrink a file by at most 20 percent and retire at most 10 entries |
| Problem issues and known-error records | The apply script, through the issue path | One problem issue per fault class |
| Brief templates, scripts, runbooks, harness settings, and agent instructions | Reviewed pull request from a separate review run | Passes the [evaluation](#evaluation-before-adoption) first |
| A delta set over the shrink limits | Reviewed pull request | Same as the row before |
| Review templates, the replay set, apply script checks, error budget definitions and targets, the allocation rule, and this loop's own brief | A separate pull request with a different maker and reviewer, outside the loop's own | tbhb approves |

Models never rewrite a whole file. Each delta is one of `add`, `update <id>`, or `retire <id>`. It states a reason and lists evidence ids. A retired entry moves to an archive outside the load path. The archive keeps the last copy, and the script refuses a delta without evidence.

The always-loaded memory index stays within the harness load limit of 200 lines and 25 KB. It has one line per entry, with detail in topic files. Each entry counts helpful and harmful uses. When a run cites an entry and then fails, the harmful count rises, and a high harmful count queues the entry for review.

Age alone never retires a record. The loop improves what runs use, and it moves entries out of always-loaded context when the size budget overflows. Search still finds a record after it leaves the index.

When the model changes, the daily pass looks for brief sections and memory rules the new model no longer needs. It proposes removing them by pull request.

## Evaluation before adoption

Each stage starts after the one before it passes.

1. **Deterministic gates**, on each change. The rendered brief parses and fits its size cap, the scripts' tests pass, and the memory index fits its load limit. Memory deltas also pass a self-probe: the run asks memory questions it should answer ("what's the rule for X?"), and a lost answer stops the pass.
2. **Targeted replay** of brief templates or harness settings. A script picks past runs by run type and fault class, then replays those the change could affect. It starts with 5 items and moves to the full set if those don't get worse.
3. **Canary**, after merge. The new template runs on one lane for 3 hours. If that lane's fault rate exceeds its 7-day rate by more than 10 points, the apply script reverts the change.

The replay set holds between 20 and 50 past runs drawn from real faults, and tools maintains it, outside the loop's reach. The change author sees its target part, and the apply script alone reads its held-out part. Each replay reports these figures:

- whether the change fixed the target fault
- whether it fixed related faults
- the net change on held-out items

The pull request merges when the replay shows the target fault gone and the held-out pass count down by at most 1 item. With 2 trials, a smaller difference counts as noise.

Run logs record the brief version, the inputs, and the head commit, which a replay needs. Design choices set the 5-item first stage, the 3-hour canary, the 10-point revert, and the adoption margin.

## Fault-class path

This adapts FitSM problem management and the Site Reliability Engineering (SRE) postmortem practice ([appendix A](A-evidence.md#reliability-practice)).

1. **Criteria, set in advance.** A run that ended lost, a hand repair or rescue, an operator intervention, or a script that differs from its specification.
2. **Fault class key.** End code plus the normalized last error line plus the stage. The run groups qualifying events by key into the fault-class register, one row per class.
3. **Threshold.** A class seen 3 or more times in 24 hours or on 2 or more hosts. A class using more than 20 percent of a loop's 7-day error budget also qualifies, as does any operator intervention.
4. **Problem issue.** One per class. Its `source` field gives the fault class, and its `demand` field gives runs affected and minutes lost. Planner runs rank improvement issues by demand. Problems without a workaround come first, then specification differences on running scripts, then stale notes.
5. **Known-error record.** Once the loop finds the cause or a workaround, it writes the symptom, the place it happens, the workaround, the cause, and the source. Briefs cite it, and the precedent list includes it.
6. **States.** Open, then known error, then resolved when the fix merges. Closed comes after the fix is in force everywhere and the class hasn't recurred for 24 hours. A recurrence reopens the same issue.
7. **Blameless wording.** The cause states a system cause. It doesn't blame a harness or a model.
8. **Security classes** also record a fix-or-accept decision, following task RV.2.2 of the Secure Software Development Framework (SSDF). An accepted class becomes a security-debt row with a review date, while a P0 security finding bypasses the share.

Design choices set the 3-in-24-hours threshold and the 24-hour quiet period. The 20 percent budget rule comes from the SRE error budget policy.

## Decision records

Both apply scripts write a decision record whenever a share changes, an exemption applies, an agent edits the strategy record, or a run departs from precedent. Its fields borrow from architecture decision records (ADRs), their Markdown variant, and the W3C Provenance (PROV) model:

```yaml
id: <UUIDv7>
status: active          # proposed | active | superseded | withdrawn
decided_by: planner     # a role or duty, never a session
recorded_by: <run id>
valid_from: "2026-11-28"
valid_to:               # empty while in force
recorded_at: "2026-11-28T21:30:00-05:00"
scope: [factory]
supersedes: [<id>]
superseded_by: []
evidence: [<run id>, <issue id>, <commit>]
undo: text
confirmation: how a check confirms compliance
```

Scripts never edit the text of a superseded record. Whoever adds a new record also sets `superseded_by` and `valid_to` on the old record, and a lint check fails on a one-way link.

The precedent query filters by structure, then searches text, then follows one hop:

1. Select active decisions whose scope matches.
2. Search titles and bodies for the task's key terms.
3. Follow `supersedes` and `evidence` one hop, and resolve each chain to its newest record.
4. Put a short list in the brief with id, title, decider, `valid_from`, and the one-line rule.

On demand, a script builds an edge list in `JSONL` from the front matter of each record. That list is the whole graph. Nobody maintains a separate copy.
