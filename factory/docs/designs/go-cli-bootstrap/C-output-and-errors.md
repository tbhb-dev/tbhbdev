---
type: Design Appendix
title: Output and errors
description: Preserve the protocol of each public entry and map typed errors at one boundary.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Output and errors

[Design overview](README.md)

<!-- cspell:words ghcmd -->

## Dispatch before parsing result flags

Resolve the registered command path and its class first. Use Cobra and `pflag` for result commands. Route hooks through their harness input adapters. Wrappers receive the untouched argument slice after their prefixes. For mixed namespaces, classify the subcommand, including the Python paths `pr hook`, `identity record` and `install --hook`. Preserve each grammar's own options. Python evidence at `ec917d3c48cf` under `factory/cli/src/tbhbdev/` includes `cli.py`, `command.py`, `guard/gh_pr/command.py` and `bazel/wrapper.py`. [Port map](I-port-map.md)

| Class | Input and streams | Status contract |
| --- | --- | --- |
| New result commands | Typed request in, one result on stdout. Usage hint or diagnostic on stderr. | Success/help 0, flag/config/budget/deadline/HTTP failure 1, user interruption 2, missing credential or HTTP 401 on the authenticated read 4. For 404 say missing or inaccessible. |
| Ported result commands | Preserve each leaf's existing text, JSON schema, or raw output. `admin --json` takes a request body. `review policy check` may write a JSON failure and a diagnostic. | Preserve the leaf's typed cases, including usage 64 or 2 as applicable, stale note 75, and `admin` refusal 3. Pin exceptions in the port's fixture before switching callers. |
| Hooks | Decode the harness payload on stdin, or the hook's declared `argv` and stdin. Return only protocol bytes and the allowed diagnostic. | When it blocks, a guard returns 2 with its reason on stderr. A PR guard denial writes the harness JSON and returns 0. Startup failure for a fail-closed hook returns 2. A best-effort recording hook preserves its existing success-on-error behavior. |
| Wrappers | Forward opaque arguments, stdin, stdout and stderr to the child, including flags spelled `--json` or `--plain`. | Return the child status without an extra diagnostic. Preserve signal termination through exec where possible or use the wrapper's documented signal convention. Match its own launch/usage failure codes. |

Use one shared `factory/support/errs` type with code, message, fix hint, exit class, and wrapped cause. Preserve named causes such as `FlagError`, `AuthRequired`, `StaleNote` and `ChildExit`. Keep the cause and any already-reported marker through wrapping. A successful protocol denial is a typed hook result. One function in `internal/cli` matches class, command and typed outcome with `errors.As`, writes permitted diagnostics once, and returns the status to main. It owns Cobra's flag/arity errors and suppresses automatic usage and error printing. Test the whole table, including cancellation versus deadline. Domain code never prints or exits. See `issue.py`, `admin/command.py`, `guard/state.py` and `review/review_policy.py` at the revision preceding. `gh` `a2e5290`, `internal/ghcmd/cmd.go`, passes child codes through and maps an HTTP 401 to 1. The new command-line tool deliberately maps that 401 to 4 to tell its agent to sign in again.

## Resolve output once

For a result leaf, `factory/support/output` selects the writer after parsing. First use an explicit `--json`, `--format=json|plain|human` or the `--plain` shorthand. Reject conflicting explicit choices. Next use a nonempty `TBHBDEV_OUTPUT` with the same vocabulary. Reject unknown modes with the accepted values. Then consult the marker table. Finally use stream state. Write human text to a terminal and plain text to a pipe. Suppress interactive features if a marker is present, even if the explicit format selects human text. Keep help textual, including both `repo view --help --json` and `help repo view --json`.

| Marker in the output package | How to use it |
| --- | --- |
| `AI_AGENT`, `CLAUDECODE` | A nonempty value in either observed marker selects the leaf's agent default. |
| Codex, Antigravity, factory run context | Add a row with an observed marker and fixture from that harness. An unverified name has no effect. |

Agent defaults are compact JSON for structured reads and short plain text for acknowledgements. No color, spinners, pager, or prompt. Keep full detail behind a flag. Probe stdin, stdout, and stderr separately. Prompt only in interactive human mode with terminal input. Honor nonempty `NO_COLOR`, `TERM=dumb` and plain output. Progress goes to stderr. Render JSON errors on stderr with stable `code`, `message`, `hint` (fix command) and exit class. Reserve stdout for the result. Report malformed output selectors in plain text when no mode can resolve. Pin exceptions for existing wire protocols. [Human and agent standards](Q-standards.md)

## Bootstrap results

| Command | Plain result | JSON v1 fields |
| --- | --- | --- |
| `version view` (also root `--version`) | Binary, version, and commit | `schema_version`, `version`, `commit` |
| `config show [KEY]` | Key, masked or printable value, and origin | `schema_version`, entries with key, value, source, and redaction state |
| `config check` | Configuration valid | `schema_version`, `valid` |
| `repo view OWNER/REPO` | Full name, tab, then public or private | `schema_version`, `full_name`, `private` |

Write one final newline. Test every marker, empty and absent values, overlapping markers, explicit mode over environment, environment over detection, and detection over terminal. Golden-test both streams, status, and v1 schema for every leaf. Direct `fmt.Print*` and `os.Exit` within commands fail the lint check. Use Lip Gloss for human output and add an interactive library only with its first consumer.
