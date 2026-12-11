---
type: Standard
id: python
practice: software-development
title: Python standard
description: Pinned, typed, linted Python packages with mirrored tests and explicit subprocess calls.
status: active
owner: tools
updated: "2026-12-11"
---

# Python standard

<!-- cspell:words bandit complexipy deptry mccabe mutmut pyrefly vulture -->

## Purpose

Use this standard to keep Python packages on one language version, under one set of type and lint gates, with a predictable layout, explicit subprocess calls, and tests that mirror the source.
Stable rule IDs (`python-NNN`) let reviews, build briefs, and checks cite the same obligation as wording evolves.

## Scope

This standard applies to all Python source, test, and build files of any first-party Python project, in this repository or another tbhb-dev repository, including the `tbhbdev` package under `factory/cli/`. The checks named below run over that package.
The standards for [layout](python-layout.md), [testing](python-testing.md), [boundaries](python-boundaries.md), [command-line tools](python-cli.md), [observability](python-observability.md), [security](python-security.md), and [performance](python-performance.md) build on it. The [language choice standard](language-choice.md) decides when to use Python at all.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `python-001` | `must` | Target Python 3.15: keep `.python-version`, `requires-python`, and the ruff `target-version` on the same minor version. | One version means the code that runs in tests is the code that runs in production. | `//factory/cli:ruff_test` (`target-version`) and pull request review |
| `python-002` | `must` | Declare each third-party import as a dependency in `pyproject.toml` and lock it in `uv.lock`. | A locked, declared dependency set makes builds reproducible and exposes every import. | `//factory/cli:deptry_test` |
| `python-003` | `must` | Pass `pyrefly` with the `strict` preset on `src` and `tests`, checking the `linux` platform. | Strict type checking finds contract errors before a test runs. | `//factory/cli:pyrefly_test` |
| `python-004` | `must` | Pass `ruff` with `select = ["ALL"]` and a line length of 88, and justify each ignored rule in a comment. | One broad rule set and one formatter remove style discussion from review. | `//factory/cli:ruff_test` |
| `python-005` | `must` | Don't import from `__future__` to defer annotation evaluation. | Python 3.14 and later defer annotation evaluation. The import adds noise and hides real forward references. | `//factory/cli:ast_grep_no_future_annotations` |
| `python-006` | `must` | Keep function cognitive complexity and `mccabe` complexity at 15 or less. | Small, shallow functions are easier to test and review. | `//factory/cli:complexipy_test` and `//factory/cli:ruff_test` |
| `python-007` | `must` | Remove unused code instead of keeping it for a later caller. | Dead code costs review time and hides what callers use. | `//factory/cli:vulture_test` |
| `python-008` | `must` | Pass `bandit` and `pip-audit`, and give each `nosec` comment the rule IDs it silences. | Security findings in code and dependencies surface before merge. | `//factory/cli:bandit_test` and `//factory/cli:pip_audit_test` |
| `python-009` | `must` | Respect the `import-linter` layer and forbidden-import contracts, and fix a refused import by changing the design, not by adding an ignored import. | Layers keep domain code free of process and network modules and keep dependencies pointing one way. | `//factory/cli:import_linter_test` |
| `python-010` | `must` | Give each `__init__.py` a short docstring and nothing else: no imports, re-exports, or code. | Callers import from the module that defines a name. | `//factory/cli:ast_grep_empty_initializers` |
| `python-011` | `must` | Mirror the module path of `src` in `tests/unit` and `tests/integration`, omitting the top-level package folder, and move a module's tests with the module. | A reader finds the tests of a module from its path alone. | Pull request review |
| `python-012` | `must` | Don't start subprocesses or use the file system, network, or environment in a unit test. Fake the boundary. | Unit tests run quickly and give the same result each time. | `//factory/cli:ast_grep_no_io` |
| `python-013` | `must` | Start an external program from a list of arguments and with a timeout, never with `shell=True`, and prefer `tbhbdev.support.process.run` over a direct `subprocess` call. | A list of arguments prevents shell injection, and a timeout stops a hung child from hanging the tool. | `//factory/cli:bandit_test` (`B602`) and pull request review |
| `python-014` | `must` | Keep each source module to 400 code lines and each test module to 800. | Bounded files stay cohesive and quick to review. | `lint-baselines` preflight stage (merge-base allowances) |
| `python-015` | `must` | Keep branch coverage of `src` at 100%, and justify each exclusion in a comment. | Every branch of the source runs in a test. | `//factory/cli:coverage` |
| `python-016` | `should` | Keep the count of test files that depend on a source module at or below its recorded ceiling, and lower the ceiling when the count drops. | A small change reruns a large share of the tests when a module has a high test count. | `//factory/cli:test_reach_budget_test` |

## How it's checked

Each Bazel test named in the Rules table runs over the `tbhbdev` package and its tests, and `bazelisk run //:preflight -- --check <stage>` runs the stages that select tests and baselines from a branch.
`@tbhb_rules//lint:pr_size` limits the size of a pull request in the `pr-size` CI job.
Reviewers check the rules that cite pull request review. When a check refuses a change, fix the code. Never raise a ceiling or budget to pass.

## Exceptions

- `python-011`: the test files directly under `factory/cli/tests/` (such as `test_admin.py`) predate the mirrored layout. Move each one with the module it covers when that module moves or splits. Don't block a pull request on untouched files.
- `python-013`: modules that call `subprocess.run` directly instead of `tbhbdev.support.process.run` predate the helper. Route a call through the helper when you next change it.
- `python-014`: source modules already over 400 code lines may not grow. The `lint-baselines` stage compares each with its merge-base size.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Language choice standard](language-choice.md)
- [Python layout standard](python-layout.md)
- [Python testing standard](python-testing.md)
- [Python boundaries standard](python-boundaries.md)
- [Python command-line tool standard](python-cli.md)
- [Python observability standard](python-observability.md)
- [Python security standard](python-security.md)
- [Python performance standard](python-performance.md)
- [Repository instructions](../../AGENTS.md)
