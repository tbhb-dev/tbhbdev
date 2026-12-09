---
type: Architecture Overview
title: Runtime view
description: How tbhbdev-next traces request, dispatch, response, and exit through root version output and the hook fixture.
tags: [architecture, go, runtime]
status: draft
generated:
  - role: generated
    harness: antigravity
    model: unknown
    at: "2026-12-07T23:58:20Z"
---

# 6. Runtime view

## Request and dispatch

Both `tbhbdev-next` and `tbhbdev-next-e2e` build a signal-aware context with `signal.NotifyContext` for `os.Interrupt` and `syscall.SIGTERM`, wrap `os.Args[1:]`, `os.Stdin`, `os.Stdout`, and `os.Stderr` in a `cli.Invocation`, and pass them to `cli.Run` in `factory/cli/internal/cli`. `tbhbdev-next` passes a `nil` command map, while `tbhbdev-next-e2e` registers `"hook"` to exercise subcommand dispatch through the production entry point. After `cli.Run` returns, `main` releases the signal handler and exits with the returned status code.

```mermaid
flowchart TD
    A["main builds Invocation and calls cli.Run"] --> B{"ctx.Err() != nil?"}
    B -- yes --> C["writeResult writes error to Stderr, returns 2 if context.Canceled else 1"]
    B -- no --> D{"Args non-empty and Args[0] does not start with '-'?"}
    D -- no --> E["runRoot parses --help/-h, --version/-V, --json"]
    D -- yes --> F{"commands[Args[0]] exists?"}
    F -- no --> G["writeResult writes unknown command error to Stderr, returns 1"]
    F -- yes --> H["Invoke cmd with Args[1:] and unchanged Stdin, Stdout, Stderr"]
```

`cli.Run` checks `ctx.Err()` before inspecting arguments. If the caller already canceled the context, `writeResult` prints the error to `Stderr` and returns status `2` when `errors.Is(errors.Join(err, writeErr), context.Canceled)` holds, or status `1` for any other error.

When the context is active, `cli.Run` classifies the invocation before parsing flags. If `inv.Args` is non-empty and `inv.Args[0]` doesn't begin with `-`, `dispatch` looks up `inv.Args[0]` in the command map. Unknown commands write `unknown command "<name>"` to `Stderr` and exit with status `1` without parsing trailing flags. Known commands receive `inv.Args[1:]` and the caller's `Stdin`, `Stdout`, and `Stderr` streams unchanged.

## Root command and version output

When `inv.Args` is empty or starts with `-`, `runRoot` parses `--help` (`-h`), `--version` (`-V`), and `--json` using a `flag.FlagSet` configured with `flag.ContinueOnError` and output set to `io.Discard`. Parse failures and unexpected positional arguments bypass standard output, print the error to `Stderr`, and return status `1`.

Without `--version`, or when `--help` is present, `runRoot` writes `Usage: tbhbdev-next [--help] [--version [--json]]` to `Stdout`. Passing `-V` writes `tbhbdev-next dev` to `Stdout`. Passing `--version --json` encodes `{"commit":"","schema_version":1,"version":"dev"}` to `Stdout` without loading user configuration from `$XDG_CONFIG_HOME/tbhbdev/config.toml`.

| Invocation | Stdout | Stderr | Status | Fixture |
| --- | --- | --- | --- | --- |
| `tbhbdev-next` | `Usage: tbhbdev-next [--help] [--version [--json]]` | empty | `0` | `root.txtar` |
| `tbhbdev-next --help` | `Usage: tbhbdev-next [--help] [--version [--json]]` | empty | `0` | `root.txtar` |
| `tbhbdev-next -V` | `tbhbdev-next dev` | empty | `0` | `root.txtar` |
| `tbhbdev-next --version --json` | `{"commit":"","schema_version":1,"version":"dev"}` | empty | `0` | `root.txtar` |
| `tbhbdev-next --does-not-exist` | empty | `flag provided but not defined: -does-not-exist` | `1` | `root.txtar` |

## Hook fixture

`tbhbdev-next-e2e` binds `"hook"` to `runHook`. `runHook` reads `inv.Stdin` and trims surrounding whitespace, then maps `"allow"` to exit status `0` and `"deny"` to exit status `2`. Any other input writes `unexpected hook input "<value>"` to `inv.Stderr` and exits with status `1`. For `"allow"` and `"deny"`, `runHook` encodes `{"decision": "<value>", "args": [...]}` as JSON to `inv.Stdout` and returns the mapped status.

| Invocation | Stdin | Stdout | Stderr | Status | Fixture |
| --- | --- | --- | --- | --- | --- |
| `tbhbdev-next-e2e hook --help --unknown-flag -- first second` | `allow` | `{"decision":"allow","args":["--help","--unknown-flag","--","first","second"]}` | empty | `0` | `hook.txtar` |
| `tbhbdev-next-e2e hook --help --unknown-flag -- first second` | `deny` | `{"decision":"deny","args":["--help","--unknown-flag","--","first","second"]}` | empty | `2` | `hook.txtar` |
| `tbhbdev-next-e2e unknown --unknown-flag` | empty | empty | `unknown command "unknown"` | `1` | `hook.txtar` |
