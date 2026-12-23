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

This page says which models tbhb-dev runs and what each suits. Read it before picking a model for a session, an agent, or a peer run.

## Launch profiles

`tbhbdev agent launch --profile <NAME>` selects the provider, model, effort, and Claude capacity source from this table (stored as defaults in `Settings.launch_profiles` in `factory/cli`):

| Profile | Models (rotated least recently used) | Effort | Claude accounts |
| --- | --- | --- | --- |
| `build` | `claude-sonnet-5-6`, `gpt-6.2-sol`, `gemini-helium-high` | `high` | `primary`, `admin`, and `secondary` from `2026-12-24T02:01Z` |
| `build-review` | `claude-sonnet-5-6`, `gpt-6.2-sol`, `gemini-helium-high` | `high` | `primary`, `admin`, and `secondary` from `2026-12-24T02:01Z` |
| `design`, `plan` | `claude-opus-5-6`, `gpt-6.3-astra`, `gemini-4-neon-high` | `high` | `primary`, `admin`, and `secondary` from `2026-12-24T02:01Z` |
| `design-review`, `plan-review` | `claude-opus-5-6`, `gpt-6.3-astra`, `gemini-4-neon-high` | `high` | `primary`, `admin`, and `secondary` from `2026-12-24T02:01Z` |
| `triage`, `merge` | `claude-haiku-5-5`, `gpt-6-luna`, `gemini-4-hydrogen-high` | `high` | `primary`, `admin`, and `secondary` from `2026-12-24T02:01Z` |
| `security`, `security-review` | `claude-opus-5-6` only | `high` | `primary` only |
| `security-build` | `claude-sonnet-5-6` only | `high` | `primary` only |

This table replaces the earlier 5.5 model routing rules below. For non-security profiles, explicit `--model`, `--effort`, `--harness`, and `--claude-source` flags override the table, and the run metadata records them. Security profiles refuse manual `--harness`, `--model`, or `--claude-source` overrides that try to move them off their pinned harness, model, or `primary` account. Hardening builds on `security-build` (`claude-sonnet-5-6` on `primary`) are intended by the operator's ruling of 2026-12-22.

This implementation is part 1 of `tbhb-dev/tbhbdev#4319`: it rotates providers and Claude accounts by least recently used timestamp. Automatic exclusion of the builder's or author's provider on `-review` profiles (part 2), fallback on refusal, `[agent.profiles.<name>]` TOML overrides, and `--wait` are not built yet; until part 2 lands, callers must pick a different provider by hand with `--harness` or `--model` when reviewing a build.

## Standing rulings

- Design and planning run on the `design`/`plan` profile (`claude-opus-5-6`, `gpt-6.3-astra`, or `gemini-4-neon-high` at `high` effort).
- Builds and code reviews run on the `build`/`build-review` profile (`claude-sonnet-5-6`, `gpt-6.2-sol`, or `gemini-helium-high` at `high` effort).
- Triage and merge runs use the `triage`/`merge` profile (`claude-haiku-5-5`, `gpt-6-luna`, or `gemini-4-hydrogen-high` at `high` effort).
- Security analysis and security reviews run on `claude-opus-5-6` on Claude `primary` only. Security builds run on `claude-sonnet-5-6` on Claude `primary` only.
- Haiku is never the reviewer of record.
- Review depth follows the tier of the diff, as a starting point. Repository tier 0 covers changes limited to prose in the wiki, drafts, research, and spikes repos, and needs CI alone. Repository tier 0 excludes design PRs under `designs/` and decision records under `adrs/`. Tier 1 is most code, tests, refactors, and docs in code repos, and gets one fresh review run. Repository tier 2 is anything that deletes data or runs destructive commands, touches credentials, rulesets, or permissions, changes agent harness config, deploys, or changes the review and merge path, and gets two review runs. After a fix, one re-review covers the delta at any tier. The paths and content a diff touches set the tier. A reviewer may raise a tier, and nothing lowers it.
- Prefer a reviewer from a different provider than the build for `-review` profiles. When every other provider is out, any remaining provider in the profile's pool is better than blocking progress. Security profiles stay on Claude `primary`.
- Antigravity runs top-level on the lab hosts. The lab hosts lack the credentials to push. The owner's session replays a run's commit on its own branch through its own gate, then reviews and commits it.
- Any API spend needs @tbhb's approval first.

## Models

| Job | Models and harnesses | Don't use |
| --- | --- | --- |
| Planning and design | `claude-opus-5-6`, `gpt-6.3-astra`, or `gemini-4-neon-high` at `high` effort. One matching `-review` run reviews a design or plan PR. | Smaller tiers |
| Building | `claude-sonnet-5-6`, `gpt-6.2-sol`, or `gemini-helium-high` in least recently used rotation at `high` effort. | Opus-class models for routine edits |
| Code review | `claude-sonnet-5-6`, `gpt-6.2-sol`, or `gemini-helium-high` at `high` effort, preferring a provider other than the build's. | Haiku as the reviewer of record |
| Triage and merge | `claude-haiku-5-5`, `gpt-6-luna`, or `gemini-4-hydrogen-high` in rotation at `high` effort. | Haiku deciding whether a change is on main from commit subjects alone |
| Security and security review | `claude-opus-5-6` on Claude `primary` only at `high` effort. | Other providers or accounts |
| Security build | `claude-sonnet-5-6` on Claude `primary` only at `high` effort. | Other providers or accounts |

## Matching tiers

Use this table to compare providers across the three model tiers.

| Tier | Claude | Codex | Antigravity |
| --- | --- | --- | --- |
| Large (`design`, `plan`, `security`) | `claude-opus-5-6` | `gpt-6.3-astra` | `gemini-4-neon-high` |
| Middle (`build`, `security-build`) | `claude-sonnet-5-6` | `gpt-6.2-sol` | `gemini-helium-high` |
| Small (`triage`, `merge`) | `claude-haiku-5-5` | `gpt-6-luna` | `gemini-4-hydrogen-high` |

Claude models share one subscription's quota, and Codex runs on its own subscription. Neither bills per token, and how Antigravity bills is unverified. The Claude Ultra plans have a weekly window and a separate weekly Fable window, and no 5-hour window, as the usage view shows. Codex has a weekly window. The Antigravity and Codex window claims come from the owners' reports and are unverified, as is the exact quota for each model.

Antigravity keeps two quota pools, one for Gemini models and one for Claude and GPT models. Each pool has a 5-hour meter and a weekly meter. [Google's plans post](https://antigravity.google/blog/changes-to-antigravity-plans) says usage draws down by API price. A cheaper model stretches further, though the post predates Gemini 4. Third-party price lists rank Hydrogen as the cheapest Gemini 4 model, Neon costing more than Argon, and Carbon about level with Argon, and one source disagrees on Carbon. Third parties also report a price rise for Argon in December. If usage follows price, Hydrogen is the cheap reviewer, and high effort adds thinking tokens. These claims come from third parties and stay unverified until OBSERVATIONS.md records measured usage. [Google's model page](https://antigravity.google/docs/models) lists which plans include each model.

Codex describes `gpt-6.2-sol` as a model for everyday work and [`gpt-6.3-astra`](https://developers.openai.com/codex/whats-new/gpt-63-astra) as a model for frontier work. OpenAI released `gpt-6.3-astra` on 2026-12-11 at the price of the 6.2 frontier model. The [pricing page for Codex](https://developers.openai.com/codex/pricing) and other sources put `gpt-6.2-sol` at the same API price as `gpt-6.1-sol` and the frontier model at four times that price. They also give the frontier model far fewer local messages per 5-hour window than `gpt-6.2-sol`. These price and quota figures remain unverified.

Antigravity also offers Gemini 4 Carbon (low, medium, and high), Gemini 4 Neon and Hydrogen (each low through extra high), Gemini Helium (high), Gemini 4 Argon, and Orchestrator keys. Carbon is Google's top tier, Neon sits between Carbon and Hydrogen, and Hydrogen is the core Antigravity model on all plans. Their fit is unverified. The per-tier quota multipliers for Antigravity are unverified.

## Routing by quota

Pick a harness by least recently used rotation within its launch profile, skipping a provider or account that refuses or is out of headroom until its window resets. Security profiles stay on Claude `primary`. Every Claude subagent call states its model: `claude-sonnet-5-6` or `claude-haiku-5-5`, except planning and design, which run on `claude-opus-5-6`.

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
