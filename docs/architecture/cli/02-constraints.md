---
type: Architecture Overview
title: Constraints
description: The Go module boundaries, Bazel checks, and rules for sharing the command-line project with Python.
tags: [architecture, go, python]
status: draft
---

# 2. Constraints

## Go modules

Each module has its own `go.mod` and `go.sum`. The root `go.work` includes `factory/cli`, `factory/config`, and `factory/x` alongside the repository's other Go modules and supplies the pinned toolchain and module graph to Bazel. Keep the command and its domain code under `factory/cli/cmd` and `factory/cli/internal`. Put shared configuration in `factory/config` and new shared code in `factory/support` or its domain's module, not in `factory/x`, which keeps only its existing packages.

Bazel builds sibling dependencies from source in the same checkout. A standalone build resolves them from the versions and checksums in its own `go.mod` and `go.sum`. Keep those pins valid even when the workspace can resolve a sibling locally. The tidy and module scan checks use `GOWORK=off` and each module's declared dependency proxy.

## Bazel checks

The command module's Go tests and checks have their own Bazel packages. Its checks live in `//factory/cli/go_checks` and use Go targets and the `//factory/cli:go_files` group. Add new child packages to the check inputs as they land. Keep `//factory/cli` for the Python targets and the shared file and Go module inputs. `//factory/config` and `//factory/x` define checks for their own sources.

| Check | What it enforces |
| --- | --- |
| `go_arch_lint_test` | Packages follow the import rules in their module's `.go-arch-lint.yml`. |
| `go_fix_test` | The pinned `go fix` produces an empty diff. |
| `golangci_lint_test` and `go_format_test` | Sources pass lint and match the configured formatters. |
| `go_mod_tidy_test` | Module files are tidy and downloaded dependencies match their checksums. |
| `go_mod_scan_test` | Dependencies pass the scan for retractions, deprecations, and malicious modules. |
| `govulncheck_test` | Go packages pass the vulnerability check. |
| `//factory/cli/go_checks:go_deadcode_test` | The command module passes the dead code check. |
| `//:gazelle_test` | Generated Bazel build files match the sources. |

## Python and CI

`tbhbdev-next` and the Python `tbhbdev` command coexist in `factory/cli`. Keep Python sources under `src/tbhbdev`, tests at paths that mirror their modules, and Python dependencies in `pyproject.toml`. Preserve the Python Bazel labels and command table. [Python command structure](../../../factory/cli/docs/design/structure.md)

Keep Go and Python test targets in separate Bazel packages. Keep each test's dependencies within its scope and avoid catch-all test targets that would couple the languages. CI uses the Bazel dependency graph to select affected test labels and falls back to broad test patterns when selection is inconclusive.

CI measures Python coverage in a separate job when the selected labels reach `//factory/cli` or a subpackage. When selection succeeds, CI skips Python coverage for Go-only changes, where every changed path is a `.go`, `go.mod`, `go.sum`, `go.work`, or `go.work.sum` file. The selected Bazel tests still run. Mixed changes follow the label rule. A broad fallback such as `//...` keeps Python coverage enabled.
