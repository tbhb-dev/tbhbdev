---
type: Standard
id: go
practice: software-development
title: Go standard
description: Small, typed, formatted Go modules, packages, functions, and pull requests with no ambient process state.
status: active
owner: tools
updated: "2026-12-30"
---

# Go standard

<!-- cspell:words cyclop deadcode errorlint forbidigo funlen gocognit gofumpt goheader goimports golines govet govulncheck nilaway testdata wrapcheck -->

## Purpose

Use this standard to keep Go modules, packages, functions, and pull requests small, typed, formatted, and free of ambient process state.
Stable rule IDs (`go-NNN`) let reviews, build briefs, and checks cite the same obligation as wording evolves.

## Scope

This standard applies to all Go modules and Go source, test, and build files in this repository.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `go-001` | `must` | Pass `context.Context` as the first parameter of I/O, process, and network operations and use typed request and result structs at package boundaries. | Explicit cancellation and typed contracts keep domain logic testable and independent of command-line tool flags. | Pull request review |
| `go-002` | `must` | Return wrapped errors with `%w` or structured error types carrying code, message, fix hint, and exit class, and call `os.Exit` from `main` alone. | Preserving causes and exit classes lets callers act on failures without stopping tests or libraries. | `golangci_lint_test` (`errorlint`, `wrapcheck`, `forbidigo`) and `//:nogo` |
| `go-003` | `must` | Don't use ambient process globals (`os.Args`, `os.Stdin`, `os.Stdout`, `os.Stderr`, `os.Getenv`, `os.LookupEnv`) or direct `fmt.Print*` calls in domain packages and command leaves. Use injected readers, writers, and `log/slog` instead. | Injecting streams and configuration makes commands and domain logic deterministic and testable. | `golangci_lint_test` (`forbidigo`, `depguard`) and Pull request review |
| `go-004` | `must` | Use the repository's pinned Go toolchain, `golangci-lint` formatters (`gci`, `gofumpt`, `goimports`, `golines` with max line length 120), and `go.mod` / `go.sum` pins. | Pinned toolchains and formatters make builds reproducible and diffs free of style noise. | `golangci_fmt` / `format_test`, `go_mod_tidy_test`, and `go_mod_scan_test` |
| `go-005` | `must` | Keep Bazel `BUILD.bazel` files synchronized with Go sources and module dependencies using Gazelle. | Stale `BUILD.bazel` files break incremental builds and dependency visibility checks. | `//:gazelle_test` |
| `go-006` | `must` | Pass `golangci-lint` (default-all configuration), `govet` (`enable-all` with strict shadowing), root `nogo` (`vet = True`), `go_deadcode_test`, and `govulncheck_test` on every Go module. | Static analysis, dead-code elimination, and vulnerability scanning catch defects before review. | `golangci_lint_test`, `//:nogo`, `go_deadcode_test`, and `govulncheck_test` |
| `go-007` | `must` | Write type-aware custom lint rules as `golang.org/x/tools/go/analysis` analyzers under `tools/lint` registered in `//:nogo`, and syntactic lint rules as `ast-grep` rules under `lib/rules/lint/ast_grep/rules/`. | Type-aware rules catch aliases and symbol misuse at compile time, while syntactic rules remain declarative. | Pull request review |
| `go-008` | `must` | Cap each pull request at 400 added code lines and 1,500 added raw lines, and mark `go.sum` and generated files as `linguist-generated`. | Small pull requests remain reviewable and isolate failures. | `@tbhb_rules//lint:pr_size` (`pr-size` CI job, tested by `@tbhb_rules//lint:pr_size_test`) |
| `go-009` | `must` | Cap non-test Go source files at 400 code lines and Go test files at 800 code lines, moving excess test cases to `testdata/`. | Bounded files stay cohesive and quick to read and review. | Pull request review (automated file ceiling check per module planned) |
| `go-010` | `must` | Ratchet each Go package to at most 2,000 code lines and 40 exported symbols. | Bounded packages prevent monoliths and keep public APIs minimal. | `design-report` CI job for packages in `go.work` |
| `go-011` | `must` | Cap function cognitive complexity at 15, `cyclop` max complexity at 15 with package average at 10.0, and `funlen` at 60 lines and 40 statements. | Small, shallow functions are easier to reason about, test, and maintain. | `golangci_lint_test` (`gocognit`, `cyclop`, `funlen`) |
| `go-012` | `must` | Include the Apache-2.0 SPDX license header and copyright notice at the top of every Go file. | Consistent license headers meet repository compliance checks. | `golangci_lint_test` (`goheader`) and `reuse_test` |

## How it's checked

Each Go module declares Bazel test targets for `golangci_lint_test`, `go_mod_tidy_test`, `go_mod_scan_test`, `go_deadcode_test`, `govulncheck_test`, and `format_test`.
Root `//:nogo` checks Go packages during compilation, and `//:gazelle_test` verifies generated `BUILD.bazel` files.
`@tbhb_rules//lint:pr_size` enforces pull request line limits in the `pr-size` CI job.
The Actions variable `PR_SIZE_EXEMPT` lists exempt paths.
In pull requests and merge groups, `design-report` counts lines containing code in non-test declarations and exported package-level names for each workspace package.
Each metric can grow to its target.
If the base count is already higher, the job accepts that count or a reduction.
Reviewers check rules whose `enforced_by` cites pull request review against changed files until the repository merges those automated checks.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Go boundaries standard](go-boundaries.md)
- [Repository instructions](../../AGENTS.md)
