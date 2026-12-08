---
type: Standard
id: go-cli
practice: software-development
title: Go command-line tool standard
description: Build every Go binary's command tree from one constructor per command under a shared root.
status: active
owner: tools
updated: "2026-12-08"
---

# Go command-line tool standard

<!-- cspell:words cobra pflag testscript -->

## Purpose

Use this standard to build the command tree of every Go binary the same way, so that a reader who knows one command can find the parts of any other.
Stable rule IDs (`go-cli-NNN`) let reviews and build briefs cite the same obligation as the tree grows.

## Scope

This standard applies to every Go binary in this repository, including service binaries, and to each command in its tree.
The [human command-line experience](ux-cli-human.md), [agent command-line experience](ux-cli-agent.md), and [configuration](configuration.md) standards set the output, input, and settings these commands use.
The [output and exit status design](../../factory/docs/designs/go-cli-bootstrap/C-output-and-errors.md) sets the exit classes.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `go-cli-001` | `must` | Build the command tree under one root command that each binary creates, and register each namespace and leaf on its parent from its own constructor. | One root gives every binary the same help, flags, and error handling. | Pull request review (`TestRootRegistersEveryCommand`) |
| `go-cli-002` | `must` | Give each command its own constructor named `NewCmd<Name>` that takes the shared factory and returns the command. | A reader finds the whole definition of a command in one function. | Pull request review (`TestEachCommandHasConstructor`) |
| `go-cli-003` | `must` | Let a namespace construct and register only its own children. | A command can move or go away without edits elsewhere. | `go_arch_lint_test` (per-module `.go-arch-lint.yml`) and pull request review |
| `go-cli-004` | `must` | Build the tree without reading configuration, credentials, or the network, and defer those reads to the command's run function. | Help, version, and completion work with a broken environment. | Pull request review (`TestTreeBuildReadsNothing`) |
| `go-cli-005` | `must` | Give each command a runner argument that a test can replace, and keep the parsing in the constructor separate from the work in the runner. | A test checks the parsed request without running the command. | Pull request review (`TestConstructorPassesRequest`) |
| `go-cli-006` | `must` | Copy into a command's options only the factory fields that the command uses, and pass domain code values instead of the factory. | The options show a command's dependencies, and domain code stays free of the command layer. | `go_arch_lint_test` and pull request review |
| `go-cli-007` | `must` | Name each runnable path `<noun> <verb>` or `<noun> <noun> <verb>`, and add a noun in the pull request with its first command. | Callers can predict a command's path. | Pull request review (`TestCommandPathVocabulary`) |
| `go-cli-008` | `must` | Return errors from the runner to the shared exit function in `internal/cli`, and call `os.Exit` and `fmt.Print*` from no command. | One function maps each error to its exit class and writes each diagnostic once. | `golangci_lint_test` (`forbidigo`) and pull request review (`TestExitTable`) |
| `go-cli-009` | `must` | Exercise each changed command as a built binary through `testscript`, and compare each stream and the exit status. | A linked process shows the real arguments, streams, and status. | [Linked binary check](go-testing.md#linked-binary-check) |

## How it's checked

Reviewers check each rule against the changed commands and the tests that its `enforced_by` cell names.
`go_arch_lint_test` and `golangci_lint_test` enforce the import and call rules where a module defines them.
Until the command and UX test kit supplies the named tests, reviewers check each case against the changed command and its tests.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Go boundaries standard](go-boundaries.md)
- [Go testing standard](go-testing.md)
- [Human command-line experience](ux-cli-human.md)
- [Command-line UX for agents](ux-cli-agent.md)
- [Configuration standard](configuration.md)
- [Command construction design](../../factory/docs/designs/go-cli-bootstrap/B-commands-and-tests.md)
