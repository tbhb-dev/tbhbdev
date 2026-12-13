---
type: Reference
title: Model observations
description: The findings behind the model roster, grouped by model.
tags: [models, observations]
status: draft
generated:
  - role: generated
    harness: claude-code:2.1.325
    model: anthropic:claude-sonnet-5-5
    effort: medium
    surface: cli
    session: sha-256-64:15e9cbd0d8f3c40f
    at: "2026-11-22T16:05:26Z"
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Model observations

This file backs the recommendations in [README.md](README.md). Each line is one finding, grouped by model, and none is a benchmark. Every result comes from a small sample.

## Haiku

- Succeeded at classifying findings and blockers in a short code-review text, and at sorting rows of a tracker file.
- Succeeded at checking JSON run records against field rules, with planted errors only. Subtle anomalies are untested.
- Succeeded at scanning a CI log for cache failures, and said which parts it checked by search.
- Mixed on reading a long CI job log. It found the failing tests and the assertion text, but it misread two file hashes and counted one follow-on error as its own problem. Use it for triage.
- Mixed on checking a draft against a list of private strings. It missed one listed word and flagged two harmless items. Keep a search or a Sonnet read as the check.
- Mixed on reading a host snapshot. It caught a load spike, but it flagged noise and misread a CPU threshold. Treat it as a first-pass filter.
- Mixed on deciding whether a change is on main from commit subjects. It over-called “nothing yet” because work landed under different names. Give it file listings or grep output.

## Sonnet

- Succeeded at a read-only check of tracker rows against the main branch, PR state, and decision files, and marked rows that need host access as uncheckable.
- Succeeded at fixing a script, which then passed its test.

## Codex `gpt-6.1-sol`

- Succeeded at second-family code review, finding blocking security issues in two PRs that the first-family review alone stated less strongly.
- Failed at reviewing a change that tests symlink and patch-export safety. The provider's content filter refused it four times, so a Claude review run replaced it.

## Antigravity `gemini-4-argon-high`

- Succeeded at quoting a marker line from `GEMINI.md`, from `AGENTS.md`, and from both files in one directory, in headless one-shot runs. Each file loaded without a flag.
- Succeeded at running a `PreToolUse` hook before each tool call in a session, and at reading a mid-session edit of the hooks file on the next call. The agent never rewrote the file.
- Succeeded at stopping `git push` and `git reset --hard` through a `PreToolUse` hook in headless runs. Exit code 2 and a stdout `decision` of `deny` both worked, and the model saw the reason text. A hook that crashes, times out, or lacks its interpreter is untested.
- Failed at blocking `git push` through the `--settings` permissions key. None of seven shapes tried stopped the push, and the flag rejects unknown keys such as `deny`, `hooks`, and `sandbox`. Rules saved by `/permissions` are untested.
- Mixed on settings keys. `--settings` accepted `statusLine` and `model`, but its schema isn't documented in the help text. Each key needs a probe.
- Failed at writing a design draft from a nested folder of CSV results. Headless runs ended within seconds with no output on all three tries, because headless mode auto-denied the shell command that read the inputs.
- Succeeded at the same draft once the inputs were flat files in one folder. The figures it quoted were accurate against the source results, and one run is the whole test.
- Mixed on labelling evidence in that draft. Its prose was dense, and it labelled some inferred claims as measured, so check each label against the data.
- Mixed at second-family review of scorer and launcher code: in seven paired rounds on three PRs, Codex reported one to three blocking lines while agy reported none in four rounds. Both held in two rounds, and both went GO in one. Treat its go on that code as unconfirmed until a Codex review agrees, and keep it for prose and design review.

## Antigravity `gemini-4-neon-high`

- Mixed at splitting an oversized prose draft. It kept every moved line and both files fit the limit, but it dropped ten section anchors and added a `tags:` field. Check anchors and front matter after a split.
- Mixed at building a scheduled settings job. Its under-400-line claim measured 411, and it missed home-directory placeholders. Check the size and the config inputs.
- Mixed at a narrow config fix. It moved an allowlist beyond the brief, and whether that’s right is unverified. Treat `Starting points` as a hint for where a build begins, not a limit, and state any required limits in the brief.
- Succeeded at adding a metric gauge with table tests and a catalog row, and its tests passed. Nobody has reviewed the diff.
