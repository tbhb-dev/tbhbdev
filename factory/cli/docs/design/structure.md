---
type: Design Draft
title: Command-line tool structure
description: The rules for how the command-line tool's modules, imports, layers, commands, and sizes are laid out, and the check that enforces each.
tags: [design, structure]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-01T00:00:00Z"
---

# Command-line tool structure

## Summary

The tool's code is in `factory/cli/src/tbhbdev/`. Each rule below says what to do and names the check that enforces it. Where no check exists, review enforces the rule.

## Empty initializers

An `__init__.py` holds a docstring that describes the package, without imports, re-exports, or code. Reviewers keep the docstring instead of asking for an empty file. No check enforces this rule.

## Import sources

- Import a name from the module that defines it, with an absolute `tbhbdev.` path. Don't re-export names through a package initializer.
- A module imports only what it calls.
- A test imports only the module under test.
- Ruff sorts imports and treats `tbhbdev` as first-party.

## Type names

Capitalize every letter of the acronyms `API`, `GH`, `JSON`, and `OS` in class names and `type` aliases. For example, write `JSONReader` or `RemoteAPI`. Types that wrap the `gh` command can use `Gh` if their full name is in the allowlist. The `//factory/cli:lint_guards_test` target checks these names and lists the existing JSON aliases that are exempt.

## Layers

The `cli-layers` contract in `factory/cli/pyproject.toml` orders the packages from `tbhbdev.cli` at the top down to `tbhbdev.content_model` at the bottom. A module imports only from its own layer or the layers below it. Siblings joined with `:` are independent of each other. The `import-linter` check fails on a violation and on an ignored import that no longer matches.

## Command registration

Put a new module in `factory/cli/src/tbhbdev/<package>/`, with the package named for its subject, and put its tests at the mirrored path. Keep new files out of `factory/cli/src/tbhbdev/alpha/`. CI rejects them there except on cleanup branches. Bind a new command by adding one entry to the command table in `factory/cli/src/tbhbdev/cli.py`.

## Logic apart from I/O

Decision and model modules hold logic and no I/O. The `cli-decisions` contract fails when one of these modules imports `subprocess`, `socket`, `shutil`, `urllib`, `httpx`, `psycopg`, the 1Password SDK, or the runner, user configuration, or secrets modules. Modules named `decisions` or `model`, and the modules listed in the contract, are the ones it covers. The `import-linter` check enforces it.

## Module size

A source module has at most 400 code lines and a test module has at most 800. The `lint-baselines` stage of preflight applies the limits to the Git range, with allowances for modules that were already larger at the merge base. Split a module that grows past the limit, and move its tests to the matching paths in the same change.

## Lazy commands

The command table in `factory/cli/src/tbhbdev/command_table.py` maps each command name to a loader, and the loader imports the module the first time something looks up that name. The imports of command modules in `cli.py` are `lazy` imports that defer loading to first use. The unit tests of the command table cover the lookup behavior. No check enforces the use of `lazy` imports.
