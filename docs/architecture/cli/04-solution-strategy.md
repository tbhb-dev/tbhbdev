---
type: Architecture Overview
title: Solution strategy
description: How the Python-to-Go port moves through class dispatch, Go domain logic, and the repository reader, and which caller contract each port boundary links.
tags: [architecture, go, python]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-08T00:00:00Z"
---

# 4. Solution strategy

## Summary

The port moves one command at a time from the Python `tbhbdev` package to the Go `tbhbdev-next` tool. Each move crosses one of three port boundaries. Each boundary has a caller contract: the document that states what the caller of that boundary relies on. A change at a boundary keeps its contract true.

```mermaid
flowchart LR
    A["Caller: hook, script, or operator"] --> B["Class dispatch: cli.Run"]
    B --> C["Go domain logic: domain/repo"]
    C --> D["Repository reader: repo.Reader"]
    D --> E["go-github adapter"]
```

## Port boundaries

| Boundary | Go side | Caller contract |
| --- | --- | --- |
| Class dispatch | `cli.Run` in `factory/cli/internal/cli` classifies an invocation by its first argument and passes a subcommand's arguments and streams through unchanged. | [Request and dispatch](06-runtime-view.md#request-and-dispatch) lists each classification and exit status. The glossary entry for [command class](12-glossary.md#command-class) defines the terms. [Command registration](../../../factory/cli/docs/design/structure.md#command-registration) gives the Python side of the same boundary. |
| Go domain logic | `repo.ParseName` and `repo.View` in `factory/cli/internal/domain/repo` check an `owner/name` string and return an `Info` value. They never do I/O. | [Module boundaries](02-constraints.md#go-modules) keep domain code under `factory/cli/internal`. [Logic apart from I/O](../../../factory/cli/docs/design/structure.md#logic-apart-from-io) states the same rule for Python. |
| Repository reader | `repo.Reader` is the interface the domain code calls. The client in `factory/cli/internal/adapters` satisfies it. | [Command set](../../../factory/cli/docs/design/gh-read-commands.md#command-set) names the `repo info` fields a caller expects. [Command fields and refusal hints](../../../factory/cli/docs/design/gh-read-commands.md#command-fields-and-refusal-hints) gives the field list. |

## Class dispatch

`tbhbdev-next` takes over a subcommand by registering it in the command map that `cli.Run` receives. Until then the Python command table in `factory/cli/src/tbhbdev/command_table.py` serves the name. The dispatcher never parses a subcommand's flags. A ported command reads the same arguments and streams as its Python version.

## Go domain logic

The domain package contains the rules a command applies and no I/O. `repo.View` parses the name and calls the reader once. It wraps a reader error with the full name. `repo.ErrInvalidName` identifies a rejected name to the caller.

## Repository reader

All network calls happen in the adapter. Requests go to one secure origin and trust one certificate pool. Each failure becomes a sentinel error, such as the one for a missing repository.

No command calls `repo.View` yet, so the `repo info` contract in the table is the target for the first command that does. `Info` covers the default branch and the visibility, but not the head commit or the branch rules from that contract.
