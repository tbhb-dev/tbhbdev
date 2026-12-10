---
type: Standard
id: errors-and-exit-codes
practice: software-development
title: Errors and exit codes standard
description: Set the shared exit classes, one meaning per code, the field name for an exit status, and the error line format.
status: active
owner: tools
updated: "2026-12-08"
---

# Errors and exit codes standard

<!-- cspell:words forbidigo -->

## Purpose

Use this standard so that a caller can read the exit status and the error line of any command in the same way, whatever language the command uses.

## Scope

This standard applies to command-line programs in any language in the repository. It also applies to structured records that report a process exit status. Rule IDs use the prefix `errors-and-exit-codes`.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `errors-and-exit-codes-001` | `must` | Return `0` for success or help, `1` for any failure that has no other class, `2` for user interruption, `3` for a content write that a check refused, `4` for missing credentials or HTTP 401 on an authenticated read, and `75` for a content write whose target changed after the caller read it. | Callers can tell interruption and authentication from other failures. | Pull request review against the exit status cases of each changed command |
| `errors-and-exit-codes-002` | `must` | Give each exit code one meaning across all commands and languages. | A caller can act on a code without knowing which command returned it. | Pull request review |
| `errors-and-exit-codes-003` | `must` | Add a new exit code only by amending rule 001 in the same change. | The set of classes is small and every code has a documented meaning. | Pull request review |
| `errors-and-exit-codes-004` | `must` | Pass a child process's status through unchanged only when the command's help documents the pass-through. | A caller can't mistake a child's code for one of the shared classes. | Pull request review against the command's help |
| `errors-and-exit-codes-005` | `must` | Call the field, variable, or key that holds a process exit status `exit_code`. | One name lets a reader find the status in logs, results, and tests. | Pull request review |
| `errors-and-exit-codes-006` | `must` | Report each failure as one line on `stderr` in the form `error: <code>: <message>`, where `<code>` is a stable lowercase identifier with hyphens and `<message>` has no line break. | A caller can match the code without parsing prose. | Pull request review against the error fixtures of each changed command |
| `errors-and-exit-codes-007` | `must` | Write the error line once, at the process boundary, and let only `main` exit. | A failure isn't reported twice, and library code can't stop the process. | Pull request review and `golangci_lint_test` (`forbidigo`) for Go code |
| `errors-and-exit-codes-008` | `must` | Make the `exit_code` in a JSON error equal the process status and the `<code>` in the error line. | A caller gets the same answer from the stream and from the status. | Pull request review against the JSON error fixtures |

## How it's checked

Reviewers compare each changed command with this page. For each documented failure, check the process status, the error line on `stderr`, and the `exit_code` of the JSON error against the fixture for that failure. For Go code, the lint check in rule 007 covers calls to `os.Exit` outside `main`. Until a shared check covers the other rules, cite the fixture in the pull request.

## Exceptions

- `errors-and-exit-codes-002` and `errors-and-exit-codes-003`: the Bazel gate's busy exit code `75` remains. A repository hook reads it to tell a busy gate from a failure. The stale content write shares the number, and the two never meet, because the gate runs before any command.
- `errors-and-exit-codes-005`: OpenTelemetry records keep the standard attribute name `process.exit.code`, and a systemd property keeps `EXIT_CODE`. Their names belong to an external specification.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Command-line UX for agents](ux-cli-agent.md)
- [Human command-line experience](ux-cli-human.md)
