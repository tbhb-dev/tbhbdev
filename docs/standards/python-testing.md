---
type: Standard
id: python-testing
practice: software-development
title: Python testing standard
description: Test Python with pytest functions, typed fakes, an injected clock, and real boundaries where the boundary is the risk.
status: active
owner: tools
updated: "2026-12-11"
---

# Python testing standard

## Purpose

Use this standard to write Python tests that run fast and fail for one reason, with the same test doubles in each project.
Stable rule IDs (`python-testing-NNN`) let reviews and build briefs cite the same obligation as the wording evolves.

## Scope

This standard covers unit and integration tests of any first-party Python project. Where the project runs the repository's lint, the lint's baseline is the exception to the double rules.
The [Python standard](python.md) sets the language version, typing, and lint rules that these rules build on.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `python-testing-001` | `must` | Write each test as a pytest function, and share setup through fixtures. | Functions and fixtures show their inputs in the signature. | `//factory/cli:ruff_test` (`TID251`) |
| `python-testing-002` | `must` | Import `unittest.mock` and `TestCase` in no test. | A typed fake documents the boundary, and a patched attribute hides it. | `//factory/cli:ruff_test` (`TID251`) |
| `python-testing-003` | `must` | Give each fake the interface of the boundary it replaces, and keep it in `tbhbdev.testing.fakes` when more than one test file uses it. | `pyrefly` checks the fake against the real interface. | `//factory/cli:pyrefly_test` |
| `python-testing-004` | `must` | Inject the clock into code that reads the time, and pass a fixed clock from the test. | A test sets the time and doesn't patch it. | `//factory/cli:ast_grep_test_doubles` |
| `python-testing-005` | `must` | Don't patch the file system. Take a path argument and pass a temporary directory from `tmp_path`. | A real directory shows real path behavior. | `//factory/cli:ast_grep_test_doubles` |
| `python-testing-006` | `must` | Create each mock from a spec of the class it replaces. | A mock with no spec accepts calls that the real type refuses. | `//factory/cli:ast_grep_test_doubles` |
| `python-testing-007` | `must` | Don't call `monkeypatch.setattr`. Pass the replacement through an argument or a fixture. | A replaced attribute ties the test to the module's internals. | `//factory/cli:ast_grep_test_doubles` |
| `python-testing-008` | `must` | Cover each external boundary, such as a child process or a network client, with one test against the real boundary or a recorded one. | A fake can't show that the boundary behaves as the code assumes. | Pull request review |
| `python-testing-009` | `must` | Test each safety property, such as a refusal or a redaction, with an input that violates it. | A test that passes on valid input alone doesn't show the guard works. | Pull request review |
| `python-testing-010` | `must` | When you regenerate an expected-output fixture, state the revision and the reason in the pull request. | A reviewer can tell a corrected output from an accidental one. | Pull request review |
| `python-testing-011` | `must` | Give each test one reason to fail, and name it for the behavior it checks. | A failure points to the broken behavior. | Pull request review |
| `python-testing-012` | `must` | Make each test independent of order and of the other tests in the process. | `pytest-xdist` runs tests in any order. | `//factory/cli:test_reach_budget_test` and pull request review |

## How it's checked

`//factory/cli:ast_grep_test_doubles` scans the tests for the banned doubles and compares them with `test_doubles_baseline.txt`. Never add a line to the baseline to pass.
Reviewers check the rules that cite pull request review.

## Exceptions

- `python-testing-004` to `python-testing-007`: the doubles listed in `test_doubles_baseline.txt` predate the lint. Replace one when you next change its test.
- `python-testing-004`: the Ruff message for `freezegun` still names time-machine. Treat it as a pointer to an injected clock until the message changes.

## Related

- [Python standard](python.md)
- [Python boundaries standard](python-boundaries.md)
- [Go testing standard](go-testing.md)
