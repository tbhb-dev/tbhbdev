---
type: Standard
id: bazel
practice: software-development
title: Bazel standard
description: Generated build files, separate Go and Python packages, bounded tests, and hard run and CI time limits.
status: active
owner: tools
updated: "2026-12-08"
---

# Bazel standard

## Purpose

Use this standard to generate Bazel build files, separate Go and Python targets, bound tests, and hold runs and CI jobs to hard time limits.
Stable rule IDs (`bazel-NNN`) let reviews, build briefs, and checks cite the same obligation as wording evolves.

## Scope

This standard applies to every `BUILD.bazel` and `.bzl` file, test target, CI workflow job, and agent build run in this repository, whatever the language.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `bazel-001` | `must` | Generate `BUILD.bazel` files with Gazelle, and commit the regenerated output with the source change that needs it. | Generated files match their sources, so a stale file never hides a dependency. | `//:gazelle_test` |
| `bazel-002` | `must` | Keep Go and Python targets in separate Bazel packages. | A Go-only change then never triggers a Python test, and the reverse. | Pull request review |
| `bazel-003` | `must` | Declare each test target for one package's tests, and don't add a catch-all test target or test suite that gathers unrelated tests. | A narrow target keeps affected-test selection precise. | Pull request review |
| `bazel-004` | `must` | Don't create a package named `core` or `shell`. | These names describe no subject, so unrelated code collects in them. | Pull request review |
| `bazel-005` | `must` | Let each test finish inside the Bazel timeout class it declares, from short (60 seconds) up to eternal (900 seconds). | A hung test fails fast, and each test declares a class that fits its run time. | `.bazelrc` (`--test_timeout=60,180,300,900`) |
| `bazel-006` | `must` | Keep the number of test files that depend on each source module at or below the recorded test-reach budget, and lower the budget when a count falls. | A module that fewer tests depend on triggers fewer reruns when it changes. | `//factory/cli:test_reach_budget_test` |
| `bazel-007` | `must` | Keep function complexity at or below 15 in every language, the ceiling that the Go standard and the Python checks set. | Shallow functions are quick to test and to review. | `//factory/cli:complexipy_test` and `golangci_lint_test` (`gocognit`, `cyclop`) |
| `bazel-008` | `must` | Don't raise a ceiling or budget in a `BUILD.bazel` file (test-reach, complexity, size) to make a check pass. Cut the dependent tests or the size instead, or record a design reason in the same pull request, as a `Design reason:` line in its body. | A ceiling that moves down alone stops quality from eroding. | `diff-guards` job in CI (`.github/diff-guards.sh`) |
| `bazel-009` | `must` | Set `timeout-minutes` on every CI job that runs steps, with a limit of 30 minutes or fewer. | A stuck job frees its runner within a bounded time. | `@tbhb_rules//lint:job_timeouts` (jobs without a limit) and Pull request review (the 30-minute cap) |
| `bazel-010` | `must` | Cap an agent build run at 45 minutes, run each `bazelisk` command under `timeout 600`, and leave whole-repository runs to CI. | A bounded run pushes its work before it stops, and CI runs the full check. | `//:preflight` (a bare run exits with that advice) and Pull request review |

## How it's checked

`//:gazelle_test` fails when a generated `BUILD.bazel` file is stale.
`//factory/cli:test_reach_budget_test` compares the test files that reach each module with the recorded budget, and `//factory/cli:complexipy_test` applies the Python complexity ceiling.
Bazel's `--test_timeout` setting in `.bazelrc` stops a test that exceeds its class limit.
Reviewers check the rules that cite pull request review against the changed files.

## Exceptions

- `bazel-009`: `.github/workflows/macos-cache-fill.yml` sets 40 minutes, and `.github/workflows/renovate-reusable.yaml` sets 60 minutes. Both jobs run long by design, so they keep their limits until a follow-up issue splits them to fit the cap.
- `bazel-006`: `factory/cli` records counts over the median for eleven modules, such as `tbhbdev.__init__` at 407 of 423 test files. The ceilings stay as recorded and ratchet down, and a follow-up issue narrows those imports.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Go boundaries standard](go-boundaries.md)
- [Repository instructions](../../AGENTS.md)
