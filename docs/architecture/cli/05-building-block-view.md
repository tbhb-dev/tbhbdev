---
type: Architecture Overview
title: Building block view
description: The command, domain, adapter, config, and shared packages of tbhbdev-next and the import edges the architecture check allows between them.
tags: [architecture, go]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-08T00:00:00Z"
---

<!-- cspell:words gometrics releaseverify githubrepo testscript pgregory rogpeppe configtest testkit processtest -->

# 5. Building block view

## Components

The components below are the ones in `factory/cli/.go-arch-lint.yml`. Each is a Go package directory, and the architecture check allows it to import only the packages in the allowed edges that follow.

| Component | Kind | Package | Role |
| --- | --- | --- | --- |
| `main` | Command | `cmd/tbhbdev-next` | The entry point of `tbhbdev-next`. |
| `e2e_main` | Command | `cmd/tbhbdev-next-e2e` | The entry point that registers the `hook` fixture command. |
| `gometrics` | Command | `cmd/gometrics` | The Go source metrics tool. |
| `releaseverify` | Command | `cmd/releaseverify` | The release verification tool. |
| `cli` | Command wiring | `internal/cli` | Parses the root command line and dispatches subcommands. |
| `repo` | Domain | `internal/domain/repo` | Repository use cases. |
| `githubrepo` | Adapter | `internal/adapters/githubrepo` | Reads one repository through the GitHub API client. |
| `credential` | Adapter | `internal/adapters/credential` | Resolves the real `gh` executable and reads session GitHub tokens. |
| `pendingstore` | Adapter | `internal/adapters/pendingstore` | Writes pending memory records as JSON files in the user's home. |
| `worktree` | Adapter | `internal/adapters/worktree` | Discovers Git worktrees from filesystem metadata. |
| `e2e` | Test | `internal/e2e` | The end-to-end tests that run the commands with `testscript`. |

## Allowed edges

Every component may import its own package tree. The edges below are the other imports `mayDependOn` allows. A component with no edge in the diagram doesn't import any other component of the module.

```mermaid
flowchart TD
    main --> cli
    e2e_main --> cli
    cli --> pendingstore
    cli --> worktree
    githubrepo --> repo
```

The `canUse` entries allow one external package for each of these components:

| Component | External package |
| --- | --- |
| `githubrepo` | `github.com/google/go-github/v93/github` |
| `repo` | `pgregory.net/rapid` |
| `worktree` | `github.com/rogpeppe/go-internal/testscript` |
| `e2e` | `github.com/rogpeppe/go-internal/testscript` |
| `gometrics` | `golang.org/x/tools/go/packages` |

The check sets `depOnAnyVendor` to `false`, so a component may import only the vendors it lists.

## Config and shared packages

`factory/cli` has no config or shared component of its own. Sibling Go modules provide shared code and have separate `.go-arch-lint.yml` files.

| Module | Component | Allowed edges |
| --- | --- | --- |
| `factory/config` | `config` | itself |
| `factory/config` | `configtest` | `config` |
| `factory/config` | `load` | `config` |
| `factory/support` | `telemetry` | itself |
| `factory/x` | `x`, `errs`, `process`, `testkit` | itself |
| `factory/x` | `output` | `errs` |
| `factory/x` | `processtest` | `process` |

When a `factory/cli` package starts to import `factory/config` or `factory/x`, add a component for it to `factory/cli/.go-arch-lint.yml` in the same change, so the check and this view agree. The `load` component of `factory/config` may use `github.com/pelletier/go-toml/v2`, and the `testkit` component of `factory/x` may use `cobra`, `pflag`, and `testscript`.

The `telemetry` component of `factory/support` resolves OpenTelemetry endpoint settings and exports a command log record and span under the binary's service name.

## C4 workspace

[workspace.dsl](workspace.dsl) extends the [root workspace](../factory/workspace.dsl). It has a container for each Go module and a component for each documented package. Its relationships are the allowed edges and nothing else. The workspace has a component view for each container, and a context view and a container view for the tool.
