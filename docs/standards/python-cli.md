---
type: Standard
id: python-cli
practice: software-development
title: Python command-line tool standard
description: Build each Python command-line tool from one entry point, injected streams, lazy commands, and one error boundary.
status: active
owner: tools
updated: "2026-12-11"
---

# Python command-line tool standard

## Purpose

Use this standard to build every Python command-line tool the same way, so that a reader who knows one tool can find the parts of any other.
Stable rule IDs (`python-cli-NNN`) let reviews and build briefs cite the same obligation as the wording evolves.

## Scope

This standard covers each command-line entry point of any first-party Python project. New `tbhbdev` commands go to Go under the [language choice standard](language-choice.md). No Python program here serves requests or runs until stopped, so this set has no service page; a Python service needs a design under that standard first.
The [Python standard](python.md) sets the language version, typing, and lint rules that these rules build on.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `python-cli-001` | `must` | Start each tool from one `main(argv)` function that returns an exit code, and call `sys.exit` only from the `__main__` module. | A test calls `main` and reads the code. | Pull request review |
| `python-cli-002` | `must` | Pass `argv`, the input stream, and the output streams to the command, and don't read `sys.argv` or `sys.stdout` inside it. | A test supplies its own streams. | `//factory/cli:ast_grep_no_io` |
| `python-cli-003` | `must` | Write results to standard output and diagnostics to standard error. | A caller pipes the result without the diagnostics. | Pull request review |
| `python-cli-004` | `must` | Import a command's module when the command runs, and not when the tool starts. | Help, version, and completion don't load every command. | Pull request review |
| `python-cli-005` | `must` | Catch errors in one function at the top of `main`, map each to an exit code, and write each diagnostic once. | One boundary keeps messages and codes consistent. | Pull request review |
| `python-cli-006` | `must` | Use the exit codes in `tbhbdev.support.exit_codes`, and follow the form in the [errors and exit codes standard](errors-and-exit-codes.md). | One table gives each code one meaning. | Pull request review |
| `python-cli-007` | `must` | Read configuration and credentials in the command, and not while the command table is built. | Help works with a broken environment. | Pull request review |
| `python-cli-008` | `must` | Test each command's parsing separately from its work, and test the built entry point once with real streams. | A linked process shows the real arguments, streams, and status. | Pull request review |
| `python-cli-009` | `must` | Follow the [human](ux-cli-human.md) and [agent](ux-cli-agent.md) command-line experience standards for output and input. | Both kinds of caller read the same output. | Pull request review |
| `python-cli-010` | `should` | Name each command `<noun> <verb>`. | A caller predicts a command's path. | Pull request review |

## How it's checked

Reviewers check the rules that cite pull request review.

## Exceptions

- `python-cli-006`: `tbhbdev.support.exit_codes` uses 2, 64, and 75, and the `tbhbops` error lines don't follow the shared `error: <code>: <message>` form. Neither is a model for new tools. Move each to the shared form when you next change it.

## Related

- [Python standard](python.md)
- [Language choice standard](language-choice.md)
- [Go command-line tool standard](go-cli.md)
