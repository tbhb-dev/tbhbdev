---
type: Reference
title: Model roster
description: Which model each kind of work uses and how the roster changes.
tags: [models, roster]
status: draft
generated:
  - role: generated
    harness: claude-code:2.1.330
    model: anthropic:claude-sonnet-5-5
    effort: medium
    surface: cli
    session: sha-256-64:c581062e61e4c416
    at: "2026-11-22T23:30:54Z"
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Model roster

This page says which models tbhb-dev runs and what each suits. Read it before picking a model for a session, an agent, or a peer run. State the model by name on every agent call.

## Standing rulings

- Planning and design run on Opus 5.5, `gpt-6.3-astra` or Gemini 4 Carbon at medium effort, never on Sonnet. Fable runs only when the operator directs it.
- Sonnet is the default model for Claude Code sessions and Claude subagents, and it stays their fallback.
- Haiku is never the reviewer of record.
- Codex is the default harness for peer agents. Reserve Claude for peer work Codex can't do, such as work that needs an operating-system sandbox.
- Codex is the default for building. Reserve Claude builds for the gaps in the Models table.
- Codex uses `gpt-6.2-sol` for builds and everyday Codex reviews. Codex supplies the second model family for code review. The reviewer of record checks every finding.
- Review depth follows the tier of the diff, as a starting point. Repository tier 0 covers changes limited to prose in the wiki, drafts, research, and spikes repos, and needs CI alone. Repository tier 0 excludes design PRs under `designs/` and decision records under `adrs/`. Tier 1 is most code, tests, refactors, and docs in code repos, and gets one fresh review run. Repository tier 2 is anything that deletes data or runs destructive commands, touches credentials, rulesets, or permissions, changes agent harness config, deploys, or changes the review and merge path, and gets two review runs. After a fix, one re-review covers the delta at any tier. The paths and content a diff touches set the tier. A reviewer may raise a tier, and nothing lowers it.
- Pick the reviewer model by matching tier. Prefer a model of the same tier on a different provider from the build, using the Matching tiers table. When the build's provider is the last with capacity, use that provider's next tier up only for design and planning. For other work, use a Sonnet-class model on another provider, and when every other provider is out, use a Sonnet-class model on the build's own provider rather than wait. The preceding pairing ruling gives the concrete pairs, and this ruling sets the general choice.
- Opus-class models default only to design and planning, and to reviews of design and planning. The Opus class is Fable 5.2, Opus 5.5, `gpt-6.3-astra`, Gemini 4 Carbon, and Gemini 4 Neon. Every other launch (builds, code reviews, CI fixes, triage, checks) defaults to the Sonnet class or below. The Sonnet class is Sonnet 5.5, `gpt-6.2-sol` and Gemini 4 Hydrogen. Below it come `gpt-6.1-terra`, Haiku and `gpt-6-luna`. A recorded decision can state an exception. Fable 5.2 runs only on the operator's explicit direction. This rule supersedes the earlier trial of Codex builds and Opus reviews.
- Opus 5.5 writes designs, and an Opus-class model reviews each design PR, using Opus 5.5, Codex `gpt-6.3-astra` or Gemini 4 Carbon. Codex uses `gpt-6.3-astra` for the fallback and hard repository tier 2 design reviews.
- Antigravity runs top-level on the lab hosts. The lab hosts lack the credentials to push. The owner's session replays a run's commit on its own branch through its own gate, then reviews and commits it.
- Planning and design work, in a session or a subagent, follows the planning ruling: the coordinating session and every other planning or design session or subagent runs on Opus 5.5, with Fable 5.2 only on the operator's explicit direction. Every other Claude session and subagent runs on Sonnet, except the Haiku jobs in the Models table.
- The build rotation is Sonnet, Gemini 4 Hydrogen and Codex `gpt-6.2-sol`, with each review done by a different provider than the build while another provider's reviewer is available. When every other provider's reviewer is out, the review falls back to the builder's own provider, such as a Sonnet review of a Sonnet build, because a provider running out must never stop the system. Hydrogen runs at high effort. Its Terminal-Bench 4.1 score is lower than Sonnet's (57.0% against 63.9%, vendor-reported), so a lost-run count per harness decides whether it keeps the slot.
- Any API spend needs @tbhb's approval first.

## Models

| Job | Models and harnesses | Don't use |
| --- | --- | --- |
| Planning and design | Opus 5.5, `gpt-6.3-astra` or Gemini 4 Carbon at medium effort. One Opus-class run (Opus 5.5, `gpt-6.3-astra` or Gemini 4 Carbon) reviews a design PR. Fable 5.2 only on the operator's explicit direction | Sonnet or Haiku |
| Building | Sonnet-class models in rotation, namely Sonnet 5.5, Gemini 4 Hydrogen and Codex `gpt-6.2-sol`. Reserve Claude for builds Codex can't do, such as work that needs an operating-system sandbox. When Claude builds, it runs on Sonnet | Opus-class models for routine edits that a cheaper model handles |
| Code review | A Sonnet-class model from a different provider than the build, namely Sonnet 5.5, Gemini 4 Hydrogen or Codex `gpt-6.2-sol`. A Claude review run on Sonnet replaces Codex when its provider filter refuses the code. The reviewer of record checks every finding and signs | Haiku as the reviewer of record |
| Checks and scans without edits | Antigravity `gemini-4-hydrogen` once its window resets, with its results unverified. Until then, Codex or Sonnet. Sonnet for tracker checks against main. Haiku for log scans that a person or Sonnet confirms | Haiku alone on checks where a miss matters |
| Coordination sessions | Claude Code on Opus 5.5 for the coordinating session, with Fable 5.2 only on the operator's explicit direction. Planning and design sessions and subagents follow the planning row. Sonnet for every other Claude session and subagent. Codex and Antigravity are unverified for this job | Sonnet for planning or design inside the session |
| First-pass triage | Haiku, and a person or Sonnet confirms its result. Antigravity `gemini-4-hydrogen` once its window resets, unverified | Haiku deciding whether a change is on main from commit subjects alone |

## Matching tiers

Use this table to find the matching reviewer on another provider. Treat a pairing as unverified unless the Support column cites an observation. Tiers run from the top row down. Fable 5.2 ranks higher than Opus 5.5.

| Claude tier | Codex | Antigravity | Support |
| --- | --- | --- | --- |
| Fable 5.2, only on the operator's explicit direction | `gpt-6.3-astra` | `gemini-4-carbon`, Google's top tier | Unverified |
| Opus 5.5 | `gpt-6.3-astra` for the fallback or a hard review, otherwise `gpt-6.2-sol` at high effort | `gemini-4-neon` or `gemini-4-carbon`. Neon sits between Carbon and Hydrogen | Unverified, though Neon's Artificial Analysis score of 62 is higher than the 59 for Opus 5.5 |
| Sonnet | `gpt-6.2-sol` | `gemini-4-hydrogen`. `gemini-4-argon` is about Sonnet-class on the Artificial Analysis index | [OBSERVATIONS.md](OBSERVATIONS.md) records `gpt-6.1-sol` reviewing Claude's code with success, and Antigravity reviewing scorer and launcher code with mixed results. The `gpt-6.2-sol` and Hydrogen pairings are unverified |
| Between Sonnet and Haiku | `gpt-6.1-terra` | None named | Unverified. Terra's own numbers are unverified |
| Haiku | `gpt-6-luna` | None named | Unverified. Luna's own numbers are unverified |

Claude models share one subscription's quota, and Codex runs on its own subscription. Neither bills per token, and how Antigravity bills is unverified. The Claude Ultra plans have a weekly window and a separate weekly Fable window, and no 5-hour window, as the usage view shows. Codex has a weekly window. The Antigravity and Codex window claims come from the owners' reports and are unverified, as is the exact quota for each model.

Antigravity keeps two quota pools, one for Gemini models and one for Claude and GPT models. Each pool has a 5-hour meter and a weekly meter. [Google's plans post](https://antigravity.google/blog/changes-to-antigravity-plans) says usage draws down by API price. A cheaper model stretches further, though the post predates Gemini 4. Third-party price lists rank Hydrogen as the cheapest Gemini 4 model, Neon costing more than Argon, and Carbon about level with Argon, and one source disagrees on Carbon. Third parties also report a price rise for Argon in December. If usage follows price, Hydrogen is the cheap reviewer, and high effort adds thinking tokens. These claims come from third parties and stay unverified until OBSERVATIONS.md records measured usage. [Google's model page](https://antigravity.google/docs/models) lists which plans include each model.

Codex describes `gpt-6.2-sol` as a model for everyday work and [`gpt-6.3-astra`](https://developers.openai.com/codex/whats-new/gpt-63-astra) as a model for frontier work. OpenAI released `gpt-6.3-astra` on 2026-12-11 at the price of the 6.2 frontier model. The [pricing page for Codex](https://developers.openai.com/codex/pricing) and other sources put `gpt-6.2-sol` at the same API price as `gpt-6.1-sol` and the frontier model at four times that price. They also give the frontier model far fewer local messages per 5-hour window than `gpt-6.2-sol`. These price and quota figures remain unverified.

Antigravity also offers Gemini 4 Carbon (low, medium, and high), Gemini 4 Neon and Hydrogen (each low through extra high), Gemini 4 Argon, and Orchestrator keys. Carbon is Google's top tier, Neon sits between Carbon and Hydrogen, and Hydrogen is the core Antigravity model on all plans. Their fit is unverified. The per-tier quota multipliers for Antigravity are unverified. Use `gemini-4-hydrogen` for Antigravity checks without edits until observations say otherwise.

## Routing by quota

Pick the harness by its remaining weekly headroom. Send reviews, log scans, state checks, triage, and other checks without edits to the harness with the most headroom. Once its window resets, Antigravity takes that peer work on `gemini-4-hydrogen`. Builds rotate over Sonnet, Hydrogen and Codex `gpt-6.2-sol`, and a harness that's out leaves the rotation until its window resets. Every Claude subagent call states its model. That's Sonnet or Haiku, except for planning and design, which run on Opus 5.5.

## Sources

- [Anthropic models overview](https://platform.claude.com/docs/en/about-claude/models/overview) for the Claude tiers.
- [OpenAI model list](https://platform.openai.com/docs/models) for `gpt-6.3-astra`, `gpt-6.2-sol`, `gpt-6.1-terra` and `gpt-6-luna`.
- Google's Antigravity posts on Carbon and Neon, found through [Google's model page](https://antigravity.google/docs/models), and its [Hydrogen post](https://antigravity.google/blog/gemini-4-hydrogen-in-google-antigravity/).
- [Artificial Analysis leaderboard](https://artificialanalysis.ai/leaderboards/models) for the index scores. Neon scores 62, level with `gpt-6.3-astra` and higher than Opus 5.5 at 59. Hydrogen scores 54, near Sonnet 5.5 at 55 and `gpt-6.2-sol` at 57. Hydrogen costs $1.50 and $7.50 per million tokens, and Neon costs $3 and $15.
- Terminal-Bench 4.1 for the terminal figures, where Hydrogen's 57.0% is vendor-reported.

Unverified: the Antigravity per-tier quota multipliers, and every figure for Terra.

## Not yet decided

Host ops, console work, grading evaluations, and approver verdicts have no recommendation yet.

## Updating this page

Base every recommendation change on support from [OBSERVATIONS.md](OBSERVATIONS.md) or a ruling, and say `unverified` for any claim without support. Use the wiki's TEMPLATE.md, check the change against its WRITING.md, and have it reviewed with its REVIEW.md.
