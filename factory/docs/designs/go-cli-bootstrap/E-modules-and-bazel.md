---
type: Design Appendix
title: Modules and Bazel
description: Separate the three module roots, isolate Go CI and verify both ways of resolving a sibling.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Modules and Bazel

[Design overview](README.md)

<!-- cspell:words errortype gopls nilaway -->

Repository evidence on this page is at `ec917d3c48cf`. New module paths share `go.tbhb.dev/tbhbdev/factory/` with suffixes `cli`, `config` and `x`. The vanity prefix keeps imports independent of hosting. Existing modules keep their published GitHub identities. Use the Go 1.27 workspace and its pinned toolchain. Add each new `go.mod` to `go.work` with a real package for Gazelle. Add `README.md` and `OWNERS` to config and x. See `go.work`, `MODULE.bazel`, `factory/README.md` and `factory/agent-capacity/go.mod`.

## Bazel packages and CI

Keep `//factory/cli` Python-only apart from exporting module and lint inputs. Put command-line tool Go checks in `//factory/cli/go_checks`. Give them the root `go.mod` and a Go-only `filegroup` that gathers sources and tests across child BUILD boundaries, including new packages as they land. Use that group for `expect_linted`. Go code goes in child packages under `cmd` and `internal`. Config and x own their module checks. Set each Gazelle prefix and `# gazelle:map_kind go_test go_test //factory:go.bzl`. Include the new packages in `repo_files`, preserve all Python labels, and keep its manifest independent. See `AGENTS.md`, `BUILD.bazel`, `factory/BUILD.bazel` and `factory/cli/BUILD.bazel`.

In `.github/workflows/ci.yml`, select Python coverage on affected Python labels (root Python targets, `src`, `tests` and `checks`), relevant Python-wide changes or a broad fallback such as `//...`. Allowlist root Python targets. Exclude `//factory/cli:repo_files`, `:markdown`, exported Go inputs, and Go targets. Test Go-only, Python-only, mixed and fallback selections against the actual affected-target output. Never attach a Go label to a Python catch-all. Run `//:gazelle` and `//:gazelle_test` and check the generated Python labels against the baseline.

## Commit and dependency pin checks

Gazelle reads `go.work`. The authoritative Bazel release builds **the sibling source in the tagged commit**. The `require` entry for the command module and its `go.sum` instead describe a standalone consumer and populate `go_mod_proxy.from_file` for isolated module checks. Resolve the published dependency through the proxy. Register each module's sums with the Bazel proxy and lock its dependencies. Check this distinction by resolving the sibling import to a main-repository label and by building with `GOWORK=off` against its published zip. See `MODULE.bazel`, `lib/rules/go/private/go_mod_proxy.bzl` and `lib/rules/go/private/go_mod_tidy.sh.tpl`.

**Prerequisite for the first sibling import.** Require the filed sibling-module rules chore and its two-module fixture to pass on main. The source aspect follows `deps` and `embed` across modules. Arch lint and the unit rules currently reject files outside the module prefix. The chore supplies the sibling from the proxy in scratch modules while preserving errors for unrelated files.

At `b2ead4cb51fb`, `lib/rules/go/private/golangci_lint.bzl` follows `deps` and `embed`, then calls `_lint` for Go targets in the same repository with the consumer’s config and `_go_mod`. The runner changes into that module directory. Issue L1 restricts direct lint actions to the module package and its descendants when the rule supplies `_go_mod`. Match a whole path segment, including the root-module case, and preserve traversal and behavior without `_go_mod`. In the fixture each module reports its own library and test findings under its own settings. Assert the consumer report excludes sibling files. Require both L0 and L1 before the first sibling import. Scope the `deadcode` filter to `^go[.]tbhb[.]dev/tbhbdev/factory/cli(/|$)` from the real binary. See `lib/rules/go/private/go_srcs.bzl`, `go_arch_lint.bzl`, `go_unit.bzl` and `deadcode.bzl` in the same directory.

For the first import of x or config, resolve the published module and run the tidy and module-scan checks with that dependency. Run arch lint and the `golangci` aspect. Check the binary for dead code, and check branch coverage and vulnerabilities. Verify that pkg.go.dev lists the module and that the public proxy serves its zip. Reserve the manual sibling mutation check for the nightly job. See `lib/rules/go/defs.bzl` and `lib/rules/go/private/go_mod_scan.bzl`. [Tag writers and pin check](O-tags-and-pins.md)

## Reuse the module checks

Issue 4 sets `gocognit` 15, `cyclop` package average 10 and `funlen` 60 statements, overriding agent-capacity’s 50. In each `go-lint-baselines.toml` set only `max-module-lines = 400` and `max-test-lines = 800`. [D11](H-bootstrap-checks.md) ratchets packages to 2,000 code lines and 40 exported identifiers. Move overflow test cases into `testdata/`. Keep PRs at 400 code and 1,500 raw lines. Mark `go.sum` and generated mocks, protobuf, stringer and embedded schema copies, plus the pinned `certifi/cacert.pem` `linguist-generated` in `.gitattributes`. Follow `factory/agent-capacity/BUILD.bazel` and `go_lint.bzl` in that directory. Use per-package `golangci` checks and `format_test` with `@tbhb_rules_go//:golangci_fmt`. Use `go_arch_lint_test` in all three modules from PR one. Add `gobco_test` for production packages whose tests can run without executable `runfiles`. Cover linked processes with [Bazel tests and binary data](L-testing.md). Add manual `gomutants_test` as each change adds behavior. Use the factory race-enabled `go_test` with its default small/short 60-second limit. Declare fixtures as data. Keep release binaries pure Go. See `factory/go.bzl`, `.bazelrc` and `factory/agent-capacity/cmd/agent-capacity/BUILD.bazel`.

Use `govulncheck_test(cacheable = True)` and the separate `govulncheck` run target. The module scan explicitly requires live pkg.go.dev/OSV data. Tidy uses its declared proxy. At this revision `.github/workflows/repo-checks.yml` accepts `govulncheck-target` and no in-repository scheduled caller supplies it. Add a scheduled caller for the new modules to refresh the advisory data using the existing run targets. [Testing jobs](L-testing.md)

## Tooling in the bootstrap

Add per-module `go_fix_test` in `lib/rules/go`. Run the pinned toolchain `go fix -diff ./...` on declared sources in a scratch module, with dependencies from the Bazel proxy. A nonempty fix fails the cached test without editing source. Enable it on all three new modules from their first Go PR. Migrate each existing Go module in its own fix-up PR. Keep modernize enabled in `golangci` for editor feedback.

Add `fillmore-labs/errortype` and `nilaway` to root `nogo(vet = True)`. Compilation checks pointer and value forms of errors mismatches and nil flows. Enable optional `errortype` checks individually with a clean build and failing fixture. Use its analysis package directly. Keep existing default-all `golangci`, `govet`, formatters, tidy/verify, vulnerability, `deadcode`, and race checks. [Nightly stress, fuzz and benchmarks](L-testing.md) · [Release linking](G-release-and-install.md)

Defer the `gopls` `MCP` spike to agent configuration work and `PGO` until a profile identifies a CPU-bound command.

## Writing a lint rule

Use the existing arch and forbidden-symbol checks wherever they express the rule. For new rules, resolve types in `nogo` and check syntax with a pinned ast-grep Bazel test. The [custom lint section](E-custom-lint.md) gives the first rule set, fixtures, and issue for each tool.
