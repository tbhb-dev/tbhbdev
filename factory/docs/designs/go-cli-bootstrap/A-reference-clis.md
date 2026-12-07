---
type: Design Appendix
title: Reference CLIs
description: What the three source trees do and which parts the bootstrap needs.
tags: [cli, go, terminal, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Reference CLIs

[Design overview](README.md)

<!-- cspell:words cmdutil cmdutils ghcmd glab iostreams -->

Paths on this page start at the checkout for that tool. The snapshots are `gh` `a2e5290`, `glab` `dcb20b0` and Soft Serve `e87b6c0`. Monorepo evidence on the other pages refers to `origin/main` at `ec917d3c48cf`.

## Command patterns from GitHub

| Mechanism | What the source does | What to take |
| --- | --- | --- |
| Commands | A namespace registers leaves. The leaf builds its Cobra command, binds `pflag` values into `ViewOptions`, then calls the injected `runF` or `viewRun`. Constructor and runner tests exercise different failures. See `pkg/cmd/repo/repo.go`, `pkg/cmd/repo/view/view.go` and `pkg/cmd/repo/view/view_test.go`. | Use the same split under Go's `internal` directory. |
| Factory | `pkg/cmdutil/factory.go` contains streams, a prompter and functions that supply config, HTTP clients, and repository context. `pkg/cmd/factory/default.go` wires them. A comment in the Factory warns root setup still checks config. | Build the tree without calling its providers. Test help with broken config. |
| IO | `pkg/iostreams/iostreams.go` detects stdin, stdout, and stderr separately. It selects color support and paging and controls when prompts appear. `internal/prompter/prompter.go` supplies interactive and accessible prompts. | Put terminal decisions in one place. Inject streams and terminal state in tests. |
| Export | `pkg/cmdutil/json_flags.go` validates selected fields and ties `--jq` and `--template` to JSON. The exporter projects data and writes it through `IOStreams`. `repo view` can request just the API fields it needs. | Share a writer for typed results. For small records a boolean `--json` suffices. Shell callers can pipe it to jq. |
| Errors | `pkg/cmdutil/errors.go` defines `FlagError`, `SilentError`, `CancelError`, `PendingError` and `NoResultsError`. `internal/ghcmd/cmd.go` maps them once. Success is 0, failure 1, cancellation 2, auth required 4, and pending 8. `ExternalCommandExitError` preserves the child status. A root AuthError yields 4, while an HTTP 401 prints an auth hint and yields 1. The handler skips the diagnostic for a failure it already reported. An empty result or closed pager can succeed. | Give one boundary ownership of stderr and exit status. Document the codes that a bootstrap command can return. |
| Help and dispatch | `pkg/cmd/root/help.go` groups commands. `pkg/cmd/root/alias.go` expands command and shell aliases. `pkg/cmd/root/extension.go` wraps executable extensions found by the manager in `pkg/cmd/extension/manager.go`. | Register built-ins explicitly. Show help entries in the same order. User aliases and executable discovery have no bootstrap caller. |
| Config | `internal/config/config.go` wraps go-gh config. It checks per-host values before top-level values and exposes defaults, aliases, and authentication separately. | Keep credential lookup separate from deployment settings. The Python TOML defines the latter. |

## Patterns from the GitLab client

`glab` follows `gh`'s namespace and leaf layout inside `internal/commands`. The `project view` command accepts nested groups and repository URLs and separates completion from execution. The constructor takes only a Factory. The root registers GitLab concepts including merge requests, pipelines, and runners. See `internal/commands/project/view/project_view.go` and `internal/commands/root.go`.

Its Factory is a concurrency-safe interface. It caches transports and the resolved base repository. It distinguishes a client for a chosen instance from a client tied to the current repository, and resolves repository overrides. These choices serve self-managed GitLab instances and nested project paths. One GitHub repository read only needs one client method. See `internal/cmdutils/factory.go`.

`glab` records `--output json` on `IOStreams` as the flag parsing finishes. Even argument failures can then reach the output handler as JSON. `gh`'s exporter appears on the successful command's options. For the bootstrap, keep stdout for result records and give failures one diagnostic on stderr in the selected mode. See `internal/cmdutils/output_format.go` and `cmd/glab/main.go`.

## Terminal patterns in the SSH server

For style definitions, see the Lip Gloss code in `pkg/ui/styles/styles.go`. Bubble Tea supplies the model, updates, and views in `pkg/ssh/ui.go`. Without an SSH terminal, the handler in `pkg/ssh/session.go` returns before building the terminal program. In that case, `pkg/ssh/middleware.go` dispatches to command execution. Use the same terminal detection in the Go binary.

The browser starts Bubble Tea directly in `cmd/soft/browse/browse.go`. Check the Go binary's streams at each entry point. For forms, see `gh`'s `internal/prompter/huh_prompter.go`. Neither the source nor the module manifest of Soft Serve uses `huh`. Use Lip Gloss for short terminal output now. Introduce Bubble Tea for an interactive view or huh for a form when a command needs one.
