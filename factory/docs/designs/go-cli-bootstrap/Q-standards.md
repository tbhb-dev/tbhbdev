---
type: Design Appendix
title: First engineering standards
description: Land public rules with the checks that hold them in place.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# First engineering standards

[Design overview](README.md)

<!-- cspell:words benchstat errortype forbidigo nilaway testkit testscript -->

The first bootstrap PRs add these public pages under `docs/standards/` and list each in the index under **Practices**. They belong to the first wave of software development and management standards. Use the catalog and the standard page type. The Go bootstrap delivers `factory/docs/architecture/cli/` section by section. After each merge, link the corresponding design section to the new architecture page. Vale and links gate sections until DOC1 supplies `arc42_docs`. [command-line section issues](H-bootstrap-checks.md)

## Plan for `standards.md`

S0 is complete. The [standard](../../../../docs/standards/standards.md) defines the headings and rule IDs. S0b derives the standard TEMPLATE, WRITING and REVIEW files from it after DOC1. Keep the six headings in order (Purpose, Scope, Rules, How it's checked, Exceptions, Related). Front matter names the page type, ID, practice group, title, description, status, update date, and role owner.

Assign each rule a permanent `<standard-id>-NNN` ID. Give one checkable rule as must or should and explain the reason in one line. As required by `standards-007`, put the automated check label in `enforced_by` when the check exists. For a pending check, cite the manual pull request review in `enforced_by`. The reviewer checks the rule against the changed files and records the evidence. [Standard for writing standards](../../../../docs/standards/standards.md#how-its-checked) Never reuse a retired ID. Briefs and reviews cite IDs. S0b’s CUE schema puts enforcement on rules. A coverage test lists the required rules without checks, checks without rules and prose-only rules. Turn repeated misses into checks.

Review a change as a standards PR. Explain each removal or relaxation and rerun the standards and brief evaluations when a rule changes. Record exceptions inline at the site with the rule ID and reason. D1c counts them by ID in the design report. Blanket excludes fail the check. S7 adopts the shared repository docs schema when available.

## Pages for the Go standard

| Page and rule | Verification and related issues |
| --- | --- |
| `go.md`. Use typed requests/results, context, and wrapped causes. Only main exits. Shared errors include code, message, fix, and exit class. | Root `nogo` with `errortype` and `nilaway`, domain/leaf `forbidigo`, class/stream tests. Issues T2, T3, and 11. |
| `go.md`. Use the pinned toolchain, formatters, modern Go, module pins, and generated BUILD files. | Format, default-all `golangci`, vet, tidy/verify, vulnerability and `deadcode` targets, `go_fix_test` and `//:gazelle_test`. Issues T1, 1, and 4. |
| `go.md`. Cap a PR at 400 code lines and 1,500 raw lines. | PR size check. Issue 4 marks `go.sum` and generated mocks, protobuf, stringer and embedded schema copies, plus the pinned `certifi/cacert.pem` `linguist-generated`. |
| `go.md`. Cap source files at 400 code lines and tests at 800. Move excess cases to `testdata/`. Ratchet each package to 2,000 code lines and 40 exports. | Issue 4 sets the two file ceilings in each module. D11 checks package totals and export counts against base. |
| `go.md`. Cap cognitive complexity at 15, `cyclop` package average at 10, and `funlen` at 60 statements. | Issue 4 runs each module's `golangci` settings against passing and over-limit fixtures. |
| `go-boundaries.md`. Commands translate requests, domain owns policy/ports, adapters own SDKs, main wires them. Binary-specific code stays internal. Reusable code enters x, then graduates to one support module with two consumers, passing mutation, and docs. | Deny-by-default arch tests in every module, forbidden-symbol fixtures and the graduation Chore's move and pin check. [Allowed edges](J-boundaries.md) |
| `go-boundaries.md`. Keep fakes beside the package, shared harness in support/testkit and binary tests in internal/e2e. | `testonly` target analysis, file-level test-import check and illegal-edge fixture in issue T4. [Package list](K-experimental-packages.md) |
| `go-testing.md`. State the property, kind, safety or liveness, assumptions, and witness. Exercise boundaries with race-enabled tests, rapid, checked-in fuzz seeds and a real binary. Replay model traces for loop ports. | B1 tests for named property, kind, assumptions, and witness in the build record. The reviewer checks the statement against the test. Use `go_test`, including `testscript` with explicit `runfiles` for the linked process, gobco for production packages, and TLA+/Alloy replay. Native fuzz and mutation run nightly. Issue 5 and T5 cover fuzz and changed-test stress. [Testing](L-testing.md) |
| `go-performance.md`. Establish budgets on the first build, per platform. Gate deterministic work on PRs and measure time on quiet nightly runners. | Import graph, init allowlist and bytes/allocs, hot allocations, zero eager calls and release size tests (T6). Hyperfine p95, `benchstat` and size diff (20). [Budgets](F-telemetry-and-startup.md) |

[Human and agent UX rules and checks](Q-ux-standards.md)

## Configuration standard

| Rule | How it's checked |
| --- | --- |
| Defaults < system < `XDG` user < committed repo < repo-local < worktree < environment < explicit flags. Use the [source table](D-config-sources.md) for replacement and skip controls. Read once, pass immutable typed values, resolve base directories centrally. | Pairwise precedence/origin golden files, changed-flag tests, isolated home, poisoned environment and provider call counts (8 to 10). |
| One versioned schema declares every key's type, default, description, and owning command. Reject unknown keys and bad values with source, key, and fix. | Registry-to-reader and reader-to-registry coverage, rejection fixtures, CUE/Go parity and migration golden files (9 to 10). Regenerate the config reference in a temp directory and diff it (U2). |
| Store secret references, resolve at the consuming adapter and mask in `config show` and logs. `config check` validates offline. | Registry-driven redaction test for every secret key, sentinel in both streams and logs, and a resolver that fails if called during show/check (13, 19). |

S2 adopts the [fake and time rules](M-test-doubles-and-models.md). S1 adopts the [custom lint rules](E-custom-lint.md) (T7a, T7b). S6 includes the [environment reference](D-environment.md) generated in U2. U1 supplies the UX test kit. U1b applies it to the reviewed names for the later release.

Apply the standards at its boundary. Existing Python interfaces use the common rules where their contract already fits. [command-line tool guidelines](https://clig.dev/) · [kubectl conventions](https://github.com/kubernetes/community/blob/master/contributors/devel/sig-cli/kubectl-conventions.md) · [Issue sequence](H-bootstrap-epic.md)
