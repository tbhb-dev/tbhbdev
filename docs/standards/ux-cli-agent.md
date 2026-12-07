---
type: Standard
id: ux-cli-agent
practice: software-development
title: Command-line UX for agents
description: Specify agent output, exit status, result schemas, and write behavior.
status: active
owner: tools
updated: "2026-12-07"
---

# Command-line UX for agents

## Purpose

Give agents results they can parse and writes they can retry.

## Scope

These rules apply to public result commands in the Go factory command-line tool. The compatibility rule also applies when porting a result command, hook, or wrapper with an existing protocol.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `ux-cli-agent-001` | `must` | Resolve output mode once in descending priority from explicit flags (`--json`, `--format`, or `--plain`), nonempty `TBHBDEV_OUTPUT`, recognized agent markers, and terminal detection. | Callers can predict the output format. | Pull request review (`TestOutputModePrecedence`) |
| `ux-cli-agent-002` | `must` | Use compact JSON for structured reads and short plain text for acknowledgments by default in agent mode. | Agents get the result in a form suited to the command. | Pull request review (`TestAgentDefaultFormat`) |
| `ux-cli-agent-003` | `must` | Suppress color, spinners, pagers, and prompts in agent mode, including when a caller requests human output. | Agents can read the output and allow the process to finish unattended. | Pull request review (`TestAgentModeSuppressesTerminalFeatures`) |
| `ux-cli-agent-004` | `must` | Require terminal `stdin` for any prompt. | A process with an open pipe can finish without input. | Pull request review (`TestIdleStdin`) |
| `ux-cli-agent-005` | `must` | Route results to `stdout` and diagnostics and progress to `stderr`. | Callers can parse the result without filtering other text. | Pull request review (`TestResultStreams`) |
| `ux-cli-agent-006` | `must` | Return `0` for success or help, `2` for user interruption, `4` for missing credentials or HTTP 401 on an authenticated read, and `1` for other failures. | Callers can distinguish interruption and authentication from other failures. | Pull request review (`TestResultExitStatus`) |
| `ux-cli-agent-007` | `must` | Match a ported command's existing protocol and exit status against compatibility fixtures. | Existing callers can still parse the streams and interpret the status. | Pull request review (`TestLegacyProtocolCompatibility`) |
| `ux-cli-agent-008` | `must` | Support `--json` on every data read and return one result that conforms to a per-command schema identified by `schema_version`. | Callers can select the schema before interpreting result fields. | Pull request review (`TestReadResultSchema`) |
| `ux-cli-agent-009` | `must` | In JSON mode, report errors on `stderr` with a stable `code`, a `message`, a `hint` with the fix command, and an exit class. | Callers can handle a failure by code and show a next step. | Pull request review (`TestJSONErrorSchema`) |
| `ux-cli-agent-010` | `must` | Bound default output and show the flag for more rows or full text when the output reaches its limit. | A large result stays within the command's documented output limit. | Pull request review (`TestDefaultOutputLimit`) |
| `ux-cli-agent-011` | `must` | Allow a caller to replay a completed write with the same inputs without repeating its effects. | Callers can retry when they lose the original acknowledgment. | Pull request review (`TestWriteReplay`) |
| `ux-cli-agent-012` | `must` | Provide `--dry-run` for each write to preview the operations that the write would execute from the same starting state. | Callers can inspect the proposed operations before applying them. | Pull request review (`TestDryRunMatchesWritePlan`) |
| `ux-cli-agent-013` | `must` | Execute `--dry-run` with zero write effects. | Callers can inspect a proposed change without changing state. | Pull request review (`TestDryRunHasNoEffects`) |

## How it's checked

These cases specify coverage for the output package and the command and UX test kit. Until an automated check exists, cite the case in pull request review and record how the changed command meets it.

- `TestOutputModePrecedence` exercises adjacent choices in the precedence order and all three format values (`json`, `plain`, and `human`). Cover redirected streams and blank, unknown, and overlapping markers. Nonempty `AI_AGENT` and `CLAUDECODE` select the agent default. Conflicting flags and invalid selectors produce a diagnostic.
- `TestAgentDefaultFormat` compares the agent output of a structured read and an acknowledgment with their expected results.
- `TestAgentModeSuppressesTerminalFeatures` requests human format under an agent marker with terminal streams. Assert zero pager and prompt calls and check both streams for escape sequences and carriage returns.
- `TestIdleStdin` runs each command with an open, idle input pipe and expects it to return before a deadline.
- `TestResultStreams` compares both streams for a successful command with progress and for a failure.
- `TestResultExitStatus` covers success, help, invalid input, a deadline, interruption, missing credentials, and HTTP failures including 401 on an authenticated read.
- `TestLegacyProtocolCompatibility` runs the port against fixtures from the original command. Check protocol bytes and status for hooks. Check the arguments, streams, and status that wrappers forward.
- `TestReadResultSchema` checks that `stdout` from each `--json` read contains one result that matches the schema for its version.
- `TestJSONErrorSchema` triggers each documented error class in JSON mode. Parse `stderr` and compare the error fields and process status with the contract.
- `TestDefaultOutputLimit` checks the default byte ceiling and flag hint against a result that exceeds the limit. Request expanded output with the flag and check that it includes the requested rows or text.
- `TestWriteReplay` runs a write twice with identical inputs against a fake backend. Assert the documented replay result and status, with the effect count unchanged after the second call.
- `TestDryRunMatchesWritePlan` previews and applies a write from the same initial fixture state. Compare the operations and the projected outcome, including exit class.
- `TestDryRunHasNoEffects` checks for an empty backend write log and unchanged state after a preview.

## Exceptions

`ux-cli-agent-007` takes precedence for the parts of a ported command covered by an existing protocol fixture. A port keeps those bytes and status codes so current callers can continue to use the command.

## Related

- [Standard for writing standards](standards.md)
- [Output and errors design](../../factory/docs/designs/go-cli-bootstrap/C-output-and-errors.md)
- [Command and UX test kit plan](../../factory/docs/designs/go-cli-bootstrap/H-bootstrap-tooling.md)
