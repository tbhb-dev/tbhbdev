---
type: Architecture Overview
title: Glossary
description: The terms invocation class, fixture hook, test wrapper, and command result as the command dispatch fixtures use them.
tags: [architecture, go]
status: draft
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    at: "2026-12-10T21:57:18Z"
---

# 12. Glossary

Each term below matches the command dispatch tests in `internal/cli/root_test.go` and the end-to-end script `internal/e2e/testdata/hook.txtar`.

| Term | Meaning |
| --- | --- |
| Invocation class | The kind of an invocation, decided from its first argument before any flag parsing: an argument that doesn't start with `-` names a subcommand to dispatch, and any other invocation belongs to the root command. |
| Fixture hook | A subcommand registered under the name `hook`. It reads the decision from standard input and writes a JSON response with the `decision` and the `args` it received. It exits with status 0 for `allow` and 2 for `deny`. The end-to-end fixture registers it in the test binary and nowhere else. |
| Test wrapper | The `tbhbdev-next-e2e` test binary. Its `main` registers the fixture hook and passes the process arguments and streams to `cli.Run`, the dispatch code that `tbhbdev-next` also uses. |
| Command result | The exit status that `cli.Run` returns, with the output a command writes. The dispatcher passes a dispatched command's status through unchanged. An unknown command writes `unknown command "NAME"` to standard error and returns 1, and a canceled context returns 2. |

## Invocation class

The dispatcher removes the command name and passes the remaining arguments to the command without parsing them, along with the standard input, output, and error streams. The fixtures pass `--help` and `--unknown-flag` after `hook`, and the fixture hook receives them as ordinary arguments. The dispatcher parses flags such as `--help` and `--version` when the first argument starts with `-` or is absent.

## Command result

| Case | Standard output | Standard error | Status |
| --- | --- | --- | --- |
| Fixture hook input `allow` | `{"decision":"allow","args":[...]}` | Empty | 0 |
| Fixture hook input `deny` | `{"decision":"deny","args":[...]}` | Empty | 2 |
| Unknown command | Empty | `unknown command "NAME"` | 1 |
