---
type: Design Appendix
title: Standards for terminal and command output
description: Check command behavior for people and agents.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Standards for terminal and command output

[Design overview](README.md)

S4 and S5 use the rule format in the [standards catalog](Q-standards.md).

## Terminal output for people

| Rule | How it's checked |
| --- | --- |
| Give each leaf an imperative short line, usage, a runnable example, and documented exit classes. Use lowercase hyphenated flag names with consistent meanings. Suggest a likely typo without executing it. | U1 walks Cobra metadata and compares shared flag types/descriptions. Test that a typo suggests the intended leaf without running it. Test help at width 80 and execute examples against fixtures. |
| Explain what failed, why, and the next command to run. Send results to stdout and diagnostics and progress to stderr. | Per-leaf terminal and pipe golden files for success and each error class (11, U1). |
| Style only the stream attached to a terminal. Honor nonempty `NO_COLOR`, `TERM=dumb` and plain mode. Use text as well as color. Fit to terminal width only on a terminal. | Strip-color, pipe and narrow-terminal golden files. Check for terminal escape, carriage returns and truncated records in piped output (U1). |
| Prompt only when interactive. Provide a flag for each prompt. For a destructive action require explicit confirmation. Page or animate only on a terminal. Provide static progress text. | No-terminal timeout per leaf, fake pager, interactive confirmation and cancel fixtures (U1). |

## Command output for agents

| Rule | How it's checked |
| --- | --- |
| Resolve format once. Use `--json`, `--format`, or `--plain` if present. Otherwise check `TBHBDEV_OUTPUT`. Next detect whether an agent is running, then check the terminal. The table in `x/output` recognizes nonempty `AI_AGENT` and `CLAUDECODE`. Add Codex, Antigravity and factory context markers only with observations from those harnesses. Agent defaults give compact JSON or plain text per leaf. Suppress color and spinners. Suppress pagers and prompts. | Table test each observed marker, unknown and blank markers, overlapping choices, redirected streams and conflicting flags (11). [Mode and error contract](C-output-and-errors.md) |
| Each data read supports versioned `--json`. Keep stdout parseable and errors on stderr with machine code and fix command. Preserve documented status by command class. | Check real output against the per-command schema, compare human/JSON golden files and exercise each status (11, U1). Keep a fixture for each legacy protocol. |
| Limit default output. Bound lists and identify the flag for more rows or full text. With non-terminal stdin a command never waits for a prompt. | A large fixture checks the default byte ceiling, limit hint, and detailed mode. Run every leaf with an open, idle stdin pipe and a deadline (U1). |
| Make writes idempotent and supply `--dry-run`. Preview the same operations the write executes. | Use a fake backend to verify zero effects in preview and zero extra effects on replay. Compare projected result and exit class (U1, then each write port). |
