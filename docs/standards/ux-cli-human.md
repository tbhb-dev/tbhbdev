---
type: Standard
id: ux-cli-human
practice: software development
title: Human command-line experience
description: Help, flags, errors, and accessible terminal output for command-line users.
status: active
owner: tools
updated: "2026-12-07"
---

# Human command-line experience

## Purpose

Help people discover commands, recover from errors, and read results across terminals and pipes.

## Scope

This standard applies to help and human-facing behavior for Go command-line result commands.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `ux-cli-human-001` | `must` | Give each runnable command a short, imperative summary. | Readers can scan the command list for an action. | Pull request review against the Cobra metadata fixture |
| `ux-cli-human-002` | `must` | Include a usage line in each runnable command's help. | Readers can see where to put arguments and flags. | Pull request review against the help at width 80 fixture |
| `ux-cli-human-003` | `must` | Include a runnable example in each runnable command's help. | Readers can start from a working invocation. | Pull request review against the fixture that runs help examples |
| `ux-cli-human-004` | `must` | Document the exit classes in each runnable command's help. | Readers can interpret the command's exit status. | Pull request review against the help at width 80 fixture and the exit status in the error fixtures |
| `ux-cli-human-005` | `must` | Use lowercase words separated by hyphens in long flag names. | Readers can predict how to spell a flag. | Pull request review against the Cobra metadata fixture |
| `ux-cli-human-006` | `must` | Give a shared flag the same meaning across commands. | Readers can reuse what they learn about a flag. | Pull request review against the shared flag metadata fixture for types and descriptions |
| `ux-cli-human-007` | `must` | Suggest the intended command when an unknown name has a likely correction. | Readers can fix a typo in their next invocation. | Pull request review against the typo suggestion fixture |
| `ux-cli-human-008` | `must` | Reject an unknown command without running a suggested correction. | This prevents unintended actions after a typo. | Pull request review against the typo suggestion fixture with an execution counter |
| `ux-cli-human-009` | `must` | State what failed in each error diagnostic. | Readers can identify the failed operation. | Pull request review against the operation in the error fixture for each command |
| `ux-cli-human-010` | `must` | State why it failed in each error diagnostic. | Readers can identify the condition to resolve. | Pull request review against the cause in the error fixture for each command |
| `ux-cli-human-011` | `must` | Give the next command to run when it can resolve the error. | Readers can act on the diagnostic. | Pull request review against the fix in the error fixture for each command |
| `ux-cli-human-012` | `must` | Send results to standard output. | Readers can capture the result in a pipe or file. | Pull request review against standard output in the success fixture for each command |
| `ux-cli-human-013` | `must` | Write error diagnostics to standard error. | Diagnostics can appear even when the result goes to a file. | Pull request review of standard error in the fixture for a failed invocation |
| `ux-cli-human-014` | `must` | Send progress to standard error. | Readers can follow long operations while redirecting results. | Pull request review against progress in the success fixture for each command |
| `ux-cli-human-015` | `must` | Apply terminal style to a stream only when that stream connects to a terminal. | Readers can open redirected output as plain text. | Pull request review against the redirected stream fixture for each output stream |
| `ux-cli-human-016` | `must` | Suppress color when `NO_COLOR` has a nonempty value. | Readers can use their environment to turn color off. | Pull request review against the strip-color fixture with nonempty `NO_COLOR` |
| `ux-cli-human-017` | `must` | Suppress terminal styling when `TERM=dumb`. | Terminals with limited capabilities can still display the output. | Pull request review against the dumb terminal fixture |
| `ux-cli-human-018` | `must` | Suppress terminal styling in `--plain` mode. | Readers can request plain text from a terminal. | Pull request review against the plain mode fixture |
| `ux-cli-human-019` | `must` | Convey any meaning shown by color also in text. | Readers can understand the output with color off. | Pull request review against the strip-color fixture |
| `ux-cli-human-020` | `must` | Fit output to the terminal width when the stream connects to a terminal. | Readers can read the output in a narrow window. | Pull request review against the narrow terminal fixture |
| `ux-cli-human-021` | `must` | Preserve complete records without terminal-width wrapping in piped output. | Readers can capture each record in full. | Pull request review against the piped output fixture |
| `ux-cli-human-022` | `must` | Prompt only in interactive human mode with terminal input. | Commands return without waiting for a response from a pipe. | Pull request review against the per-leaf no-terminal timeout fixture |
| `ux-cli-human-023` | `must` | Provide a flag for every prompt. | Readers can supply every answer before the command runs. | Pull request review against the idle standard input fixture with prompt flags supplied |
| `ux-cli-human-024` | `must` | Require explicit confirmation before a destructive action. | A reader can cancel before the command makes changes. | Pull request review against the interactive confirmation and cancellation fixtures |
| `ux-cli-human-025` | `must` | Use a pager only when its output connects to a terminal. | Redirected results complete without waiting for pager input. | Pull request review against the fake pager fixture with terminal and piped output |
| `ux-cli-human-026` | `must` | Animate progress only when standard error connects to a terminal. | A pipe records each progress update without animation control characters. | Pull request review against the piped output fixture for carriage returns |
| `ux-cli-human-027` | `must` | Provide static progress text when animation is off. | Readers can follow progress in a plain transcript. | Pull request review against the piped output fixture for static progress text |

## How it's checked

Use the fixture case in each rule to check the behavior. For each runnable command, compare terminal and piped output on both streams for success and for each documented exit class. Until the kit provides the fixtures, reviewers check each case against the changed command and its tests. [Terminal output design](../../factory/docs/designs/go-cli-bootstrap/Q-ux-standards.md#terminal-output-for-people) · [Command and UX test kit plan](../../factory/docs/designs/go-cli-bootstrap/H-bootstrap-tooling.md#test-tooling-and-shared-packages)

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Output and exit status design](../../factory/docs/designs/go-cli-bootstrap/C-output-and-errors.md)
