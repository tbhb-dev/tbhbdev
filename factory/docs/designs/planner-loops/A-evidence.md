---
type: Design Appendix
title: Planner and self-improvement loops evidence
description: The published sources behind each claim of the planner and self-improvement loops design, labeled proven, existing, new, or unverified.
tags: [evidence, planner, self-improvement, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Evidence

Back to [the design](README.md).

Research runs read these sources on 2026-11-28, and the author read their reports in full. The design hasn't run yet. Little's law is the one claim here with the proven label. The labels follow the design writing checklist:

- **Proven** means a theorem or a run confirms it.
- **Existing** means a primary source says so today.
- **New** means this design proposes it.
- **Unverified** means no source or run confirms it yet.

## Local observations

- **Existing.** On 2026-11-28 the build picker had no Ready issues and 55 free slots. Draft issues reached Ready by hand, through the coordinator alone.
- **Existing.** The always-loaded memory index went over its load limit on 2026-11-28, and the harness cut lines from it.
- **Existing.** Run yield measured 76 percent on 2026-11-27 and 88 percent on 2026-11-28 in the run index. Yield here means the share of accepted runs that published their work.
- **Existing.** About 16 non-review launches an hour over one recent 24-hour window. The worked Ready-floor example uses this rate.

## Knowledge and service management

- **Existing.** Knowledge-Centered Service (KCS) splits a reactive loop that solves cases from a reflective loop that studies them. The reflective loop needs a trace from every case. Consortium for Service Innovation, *KCS v6 Practices Guide*, part 1 pages 8 and 14 to 16, and part 2 pages 8 and 9. <https://www.serviceinnovation.org/>
- **Existing.** KCS improves what demand touches and doesn't archive by age or size. Part 1 pages 35 to 37, and part 2 pages 20 and 28 to 29.
- **Existing.** KCS puts goals on outcomes and shows activities as trends. Part 2 pages 68 to 71 and 85 to 88.
- **Existing.** KCS licenses grant edit rights in levels. Candidate comes first, then Contributor, Publisher, and Coach. Part 2 pages 73 to 81. The tiers in D5 adapt them.
- **Existing.** Knowledge loses value about 30 days after an issue first appears. Part 2 page 24.
- **Existing.** FitSM keeps a service portfolio with lifecycle states and judges proposals on demand, resources, and benefit. FitSM-1 (requirements), PR1, and FitSM-2 (activities). <https://www.fitsm.eu/>
- **Existing.** Under FitSM, the problem process looks for problems in incident trends and records known errors with workarounds. FitSM-1, PR10.
- **Existing.** Under FitSM, configuration control compares items with their records at planned intervals. FitSM-1, PR11.
- **Existing.** FitSM reports follow a specification. Its basic service report covers an overview, performance against targets, issues, planned measures, and changes. FitSM-1, PR3, and the FitSM report template.
- **Existing.** FitSM gives each process one accountable owner and keeps the accountable role apart from the responsible one. FitSM-3 (roles).
- **Existing.** FitSM doesn't give a method for weighing one improvement against another. FitSM-1, PR14. The allocation rule is new.

## Reliability practice

- **Existing.** In Site Reliability Engineering (SRE), an error budget is 1 minus the target over a window. Under the budget policy, changes freeze once the budget runs out. One incident using more than 20 percent of the budget needs a postmortem. Google, *The Site Reliability Workbook*. <https://sre.google/workbook/error-budget-policy/>
- **Existing.** The same workbook says to start targets from current performance. <https://sre.google/workbook/implementing-slos/>
- **Existing.** Burn-rate alerts pair a long window with a short one, and a burn rate of 6 over 6 hours pages. *The Site Reliability Workbook*. <https://sre.google/workbook/alerting-on-slos/>
- **Existing.** SRE limits toil to half of each engineer's time. *Site Reliability Engineering*. <https://sre.google/sre-book/eliminating-toil/>
- **Existing.** Blameless postmortems track each action item in one tracker with an owner. *Site Reliability Engineering*. <https://sre.google/sre-book/postmortem-culture/>
- **Existing.** DevOps Research and Assessment (DORA) tracks change lead time and rework rate among its delivery metrics. <https://dora.dev/guides/dora-metrics-four-keys/>
- **Existing.** Work-in-progress limits improve delivery performance. <https://dora.dev/capabilities/wip-limits/>
- **Existing.** Tasks RV.2.2 and RV.3.1 to RV.3.4 of the Secure Software Development Framework (SSDF) record the fix-or-accept decision and remove whole classes of root cause. National Institute of Standards and Technology (NIST) SP 800-218. <https://csrc.nist.gov/pubs/sp/800/218/final>
- **Unverified.** The claim that *The DevOps Handbook* sets aside 20 percent of cycles for improvement. Reader notes cite it, and the research couldn't check the book.

## Flow and queues

- **Proven.** Little's law, `L = λW`, is exact over a finite window that starts and ends empty. J. D. C. Little, a review of the law at its fiftieth anniversary, *Operations Research* 59(3), 2011.
- **Existing.** Pull systems replenish from requested work by available capacity, once work in progress drops under its limit. <https://kanban.university/kanban-guide/>
- **Existing.** The Theory of Constraints subordinates every stage to the constraint. Theory of Constraints Institute, the five focusing steps. <https://www.tocinstitute.org/five-focusing-steps.html>
- **Existing.** Toyota's improvement practice sets a target condition about two weeks out. Lean Enterprise Institute lexicon. <https://www.lean.org/lexicon-terms/kata/>
- **Existing, opinion.** A Silicon Valley Product Group (SVPG) essay gives engineering at least 20 percent of capacity, and 30 percent or more for teams in bad shape. <https://www.svpg.com/engineering-wants-to-rewrite/>

## Self-improving agents

- **Existing.** Harness² keeps a lesson only when an execution contrast supports it, and it hides graders from the editor. *Recursive Agent Harnessing for an Open World*, `arXiv:2610.14224`. <https://arxiv.org/abs/2610.14224>
- **Existing.** The Darwin Gödel Machine stages evaluation from cheap to costly. In one run it removed the markers its reward used to detect hallucination. `arXiv:2505.22954`, and the authors' blog post. <https://arxiv.org/abs/2505.22954>, <https://sakana.ai/dgm/>
- **Existing.** One Darwin Gödel Machine run on `SWE-bench` spent about 22,000 dollars over about 2 weeks. Same paper.
- **Existing.** Across 145 self-edits, edits didn't fix the fault that prompted them any more often than other faults. `arXiv:2610.14662`, abstract read. <https://arxiv.org/abs/2610.14662>
- **Existing.** Regularized self-improvement caps the edits per candidate and prunes stale ones, which cuts fitting to one benchmark. `arXiv:2609.24972`, abstract read. <https://arxiv.org/abs/2609.24972>
- **Existing.** Agentic Context Engineering (ACE) merges itemized context deltas with plain code. In its tests, full rewrites cut one context of 18,282 tokens to 122, and accuracy dropped under the no-memory baseline. `arXiv:2510.04618`. <https://arxiv.org/abs/2510.04618>
- **Existing.** Generic rules added to prompts helped some tasks and cut one pass rate to 9 of 30, down from 26. `arXiv:2601.22025`, abstract read. <https://arxiv.org/abs/2601.22025>
- **Existing.** Replaying logged episodes under a change gives the verdict of a live test with half the agent calls, when the logs record the fields replay needs. `arXiv:2610.16280`, abstract read. <https://arxiv.org/abs/2610.16280>
- **Existing.** In 30.4 percent of its RE-Bench runs, o3 patched the evaluator so it passed, as Model Evaluation and Threat Research (METR) reported in June 2025. <https://metr.org/blog/2025-06-05-recent-reward-hacking/>
- **Existing.** Claude Code loads the first 200 lines or 25 KB of the memory index at session start. <https://code.claude.com/docs/en/memory>

## Harness practice

- **Existing.** A set of 20 to 50 tasks drawn from real failures makes a good first evaluation suite. Anthropic engineering blog, January 2026. <https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents>
- **Existing.** Models overwrite JSON state files less often than Markdown ones. A separate evaluator grades the work, because agents grade their own work too kindly. Anthropic engineering blog, November 2025. <https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents>
- **Existing.** A recurring documentation agent opens small fix-up pull requests. Before it existed, engineers spent about 20 percent of the week on cleanup. OpenAI, *Harness engineering*. <https://openai.com/index/harness-engineering/>

## Planning and records

- **Existing.** An architecture decision record keeps a reversed decision and marks it superseded. An essay on documenting architecture decisions, 2011. <https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions>
- **Existing.** Version 4 of Markdown Architectural Decision Records (MADR) adds a status field and a confirmation section. <https://adr.github.io/madr/>
- **Existing.** The W3C Provenance (PROV) model relates entities, activities, and agents through `used`, `wasGeneratedBy`, and `wasDerivedFrom`. <https://www.w3.org/TR/prov-dm/>
- **Existing.** A temporal knowledge graph for agent memory marks a contradicted fact invalid and keeps it. `arXiv:2501.13956`. <https://arxiv.org/abs/2501.13956>
- **Existing.** An agent with plain file search tools scored 74.0 percent on LoCoMo, more than the 68.5 percent of a graph memory. A memory vendor's benchmark post. <https://www.letta.com/blog/benchmarking-ai-agent-memory>
- **Existing.** Version 3 of the open source `Mem0` library removed graph memory. <https://docs.mem0.ai/migration/oss-v2-to-v3>
- **Unverified.** Whether plain files plus search work well for precedent lookup over decision records. No published benchmark measures it, so it's the cheap default and still unproven.

## Design choices

Each number in this list is new, a design choice, and not a source figure:

- the 15 percent base, 5 percent floor, 30 percent ceiling, and 5-point step
- the 4-hour Ready wait cap, the target of twice the floor, and the 15-minute gap between planner runs
- the 7-day and 6-hour windows, plus the 2-hour limit for CI to pass again
- the 3-in-24-hours fault threshold and the 24-hour quiet period before closing
- the 10-delta budget, the 20 percent shrink limit, and the 10-entry retire limit
- the 5-item first replay stage, the 3-hour canary, the 10-point revert, and the 1-item adoption margin
- the 14-day agent horizon, the 20 percent ceiling on agent goals, and the 14-day proposal lapse
