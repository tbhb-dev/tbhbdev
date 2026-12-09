---
type: Standard
id: go-boundaries
practice: software-development
title: Go boundaries standard
description: Layered, acyclic Go modules and packages with no leaked test helpers or transport dependencies.
status: active
owner: tools
updated: "2026-12-08"
---

# Go boundaries standard

<!-- cspell:words depguard forbidigo koanf pflag pkgtest testkit testonly -->

## Purpose

Use this standard to keep Go modules and packages layered, acyclic, and free of leaked test helpers or transport dependencies.
Stable rule IDs (`go-boundaries-NNN`) let reviews, build briefs, and architecture checks cite the same import contract as modules grow.

## Scope

This standard applies to all Go modules, internal packages, shared support packages, and Go test helpers in this repository.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `go-boundaries-001` | `must` | Separate binary modules into four layers: `internal/cmd` (flag parsing and request/result translation), `internal/domain` (policies, requests, results, errors, and port interfaces), `internal/adapters` (SDK, git, process, and filesystem implementations), and `cmd/<binary>` / `internal/cli` (wiring, IO binding, and `main`). | Layering isolates business policy from transport, SDK, and details of the command-line tool. | `go_arch_lint_test` (per-module `.go-arch-lint.yml`) |
| `go-boundaries-002` | `must` | Allow command leaves to import their own domain package and shared command-line tool wiring, and forbid leaf-to-leaf, leaf-to-adapter, domain-to-adapter, domain-to-cmd, and adapter-to-wiring imports. | Deny-by-default edges prevent cross-command coupling and keep domain packages free of transport dependencies. | `go_arch_lint_test` (per-module `.go-arch-lint.yml`) |
| `go-boundaries-003` | `must` | Forbid domain packages from importing `flag`, `os/exec`, `net`, `net/http`, command-line tool frameworks (Cobra, `pflag`), configuration loaders (`koanf`), or UI libraries (Charm), and forbid direct filesystem or process calls in command leaves. | Keeping I/O and framework imports out of domain and leaf packages preserves pure, testable logic. | `golangci_lint_test` (`depguard`, `forbidigo`) and `go_arch_lint_test` |
| `go-boundaries-004` | `must` | Keep binary-specific code under `factory/<binary>/internal/`, place new shared code in `factory/support/` when it has no domain concept, or in its domain's module otherwise, with a doc comment that specifies its operation and consumers. Don't add new packages to `factory/x/`. | `factory/support/` is the one stable home for shared code, and a domain module keeps domain code with its owner. Packages already in `factory/x/` stay there until they move. | `go_arch_lint_test` and Pull request review |
| `go-boundaries-005` | `must` | Forbid `factory/support/` from importing `factory/x/`, `factory/config/`, or `factory/cli/`, and forbid shared modules (`factory/x/`, `factory/support/`, `factory/config/`) from importing any binary module. | Acyclic module dependencies prevent circular builds and keep shared libraries reusable. | `go_arch_lint_test` and Bazel package visibility (`//factory:visibility_test`) |
| `go-boundaries-006` | `must` | Maintain a `.go-arch-lint.yml` (`version: 3`, `depOnAnyVendor: false`, `deepScan: false`) in every Go module, classifying every production package, vendor root, and test helper as its own component with explicit `mayDependOn` and `canUse` lists, and include all Go targets in `go_arch_lint_test`'s `srcs`. | Unclassified packages or implicit vendor access would bypass boundary enforcement. | `go_arch_lint_test` |
| `go-boundaries-007` | `must` | Place package fakes in `<pkg>/<pkg>test` beside the package under test, shared test harnesses in `factory/support/` (or the domain module's own test package), and binary integration tests in `internal/e2e`. Mark test-helper targets `testonly = True` in Bazel and forbid production code from importing test helpers. | Isolating fakes prevents harnesses and fixtures from leaking into production binaries. | Bazel `testonly` analysis, `golangci_lint_test` (`depguard` with `files: ["!$test"]`), and `go_arch_lint_test` |

## How it's checked

Go modules define a `go_arch_lint_test` target backed by their `.go-arch-lint.yml` file (`//factory/agent-capacity:go_arch_lint_test`, `//factory/event-gateway:go_arch_lint_test`, `//factory/github-metrics:go_arch_lint_test`).
Per-module `golangci_lint_test` targets enforce `depguard` and `forbidigo` rules, and Bazel's `testonly` attribute and `//factory:visibility_test` prevent illegal package edges across modules.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Repository instructions](../../AGENTS.md)
