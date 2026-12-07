---
type: Design Appendix
title: Commands and tests
description: Translate parsed flags into a request and keep repository rules independent of Cobra.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Commands and tests

[Design overview](README.md)

<!-- cspell:words testscript -->

The construction pattern comes from `gh` `a2e5290`, `pkg/cmd/repo/view/view.go` and `pkg/cmd/repo/view/view_test.go`. Use one command tree and one Factory per invocation. Build the tree before reading configuration or credentials. Defer telemetry export and socket connections until dispatch.

| Proposed path under `factory/cli` | Work |
| --- | --- |
| `cmd/tbhbdev-next` | Own `argv`, environment, signals, and the process exit. Construct the adapters. Hand their interfaces to the invocation. |
| `internal/cli` | Hold build info, `IOStreams`, a scoped logger, a lazy config loader, and lazy providers of domain interfaces. Bind result rendering after flags parse. Own the exit table. |
| `internal/cmd/root`, `internal/cmd/{repo,config,version}` | Register the tree. A namespace knows its own children. |
| `internal/cmd/version/view`, `internal/cmd/config/{show,check}`, `internal/cmd/repo/view` | Copy only the dependencies used by this leaf. Convert arguments to request values and send the result to the writer. |
| `internal/domain/repo` | Own `View(ctx, ViewRequest, Reader) (Summary, error)`. Enforce repository-name rules and return the canonical full name and privacy flag. |
| `internal/adapters/github` | Use `repo.Reader`. The [adapter contract](N-adapters.md) specifies token lookup, reservation, and HTTP. |

## Worked example

`NewCmdView(f *cli.Factory, runF func(context.Context, *Options) error)` returns a Cobra command. Copy a result writer and reader provider into `Options`. Bind the optional duration on this command. After parsing, `internal/cli` selects JSON, plain, or styled rendering for the invocation. Route argument errors through the same output boundary, using plain text when the mode itself is invalid.

1. The leaf requires one `OWNER/REPO`. Its argument validator calls the pure repository parser and wraps any arity or syntax failure in `cli.FlagError` for the usage hint. Reject empty components, dot segments, extra slashes, and URLs.
2. Set the typed request and record whether `Flags().Changed("timeout")`. Call the supplied `runF` or the production runner with the command context. The runner obtains settings and its reader lazily, calls `repo.View` and gives the result to the already configured writer. Domain code receives values through its inputs instead of reading a Factory nor a writer.
3. The constructor test uses the real root flags, a capturing `runF` and providers that fail if called. Check owner/name, absent versus explicit timeout, and a rejected argument with zero provider calls. Domain table tests use an in-memory reader. For the linked process, assert exact status and bytes through [`testscript`](L-testing.md).

## Help

Keep full help golden files at width 80, with plain streams, and one final newline. Test root, namespaces, and leaves. For `repo view`, check `OWNER/REPO`, `--timeout`, `--format`, `--no-user-config`, `--plain` and `--json`. Help and version work with malformed config. Human help serves both explicit help spellings. Add structured help only when a caller needs it. See [output and errors](C-output-and-errors.md).
