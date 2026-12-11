---
type: Standard
id: python-boundaries
practice: software-development
title: Python boundaries standard
description: Keep Python modules in import layers, with pure decision modules and test code in their own packages.
status: active
owner: tools
updated: "2026-12-11"
---

# Python boundaries standard

## Purpose

Use this standard to keep dependencies between Python modules pointing one way, so that a module can change without edits elsewhere.
Stable rule IDs (`python-boundaries-NNN`) let reviews and build briefs cite the same obligation as the wording evolves.

## Scope

This standard covers the imports between modules of any first-party Python project that runs `import-linter`.
The [Python standard](python.md) sets the language version, typing, and lint rules that these rules build on.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `python-boundaries-001` | `must` | Declare the project's modules in one `import-linter` `layers` contract, with the command layer on top and shared support code at the bottom. | One contract shows the direction of every dependency. | `//factory/cli:import_linter_test` |
| `python-boundaries-002` | `must` | Don't add an `ignore_imports` entry to pass a contract. Change the design so that the import isn't needed. | An ignored import hides the boundary that the contract draws. | `//factory/cli:import_linter_test` and pull request review |
| `python-boundaries-003` | `must` | Set `unmatched_ignore_imports_alerting` to `error`, and delete an ignore entry when its import goes away. | A stale entry would let the import return unnoticed. | `//factory/cli:import_linter_test` |
| `python-boundaries-004` | `must` | Put each decision in a pure module named `decisions` or `model` and let it import none of the process, network, or file-system modules. | A pure module tests with plain values. | `//factory/cli:import_linter_test` (`cli-decisions`) |
| `python-boundaries-005` | `must` | Give each component its own contract when domain code needs another component's types, and don't move the code to a shared module. | A shared module that holds domain code erases the layers. | Pull request review |
| `python-boundaries-006` | `must` | Put only helpers with no domain concept in `tbhbdev.support`, the bottom layer. | A generic helper has any caller. | `//factory/cli:import_linter_test` and pull request review |
| `python-boundaries-007` | `must` | Keep test helpers in a `testing` package that production modules never import. | Production code never loads fakes. | `//factory/cli:import_linter_test` |
| `python-boundaries-008` | `must` | Import under `TYPE_CHECKING` only the names that a type annotation needs. | The contract ignores those imports, so a runtime use would pass unchecked. | `//factory/cli:ruff_test` (`TC`) |
| `python-boundaries-009` | `should` | Keep a module's imports to the modules whose names it calls. | Fewer imports mean fewer reasons to retest. | `//factory/cli:test_reach_budget_test` |

## How it's checked

`//factory/cli:import_linter_test` runs every contract. When it refuses an import, the refusal is a design signal: change the design, not the contract.
Reviewers check the rules that cite pull request review.

## Exceptions

- `python-boundaries-002`: the `ignore_imports` entries in `factory/cli/pyproject.toml` predate this standard. Remove an entry when you next change either module. Add none.

## Related

- [Python standard](python.md)
- [Python testing standard](python-testing.md)
- [Go boundaries standard](go-boundaries.md)
