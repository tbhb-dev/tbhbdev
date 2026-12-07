---
type: Design Draft
title: Bootstrap the Go command-line tool
description: Start the Go port of the factory command-line tool with checked commands, enforced package boundaries and a separate install.
tags: [cli, go, config, bazel, design]
status: draft
owner: tools
updated: "2026-12-07"
decisions_open: 0
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->
<!-- cspell:words charmbracelet glab koanf -->

# Bootstrap the Go command-line tool

| Status | Owner | Updated | Needs from tbhb |
| --- | --- | --- | --- |
| Draft | tools | 2026-12-07 | Nothing |

## Summary

`tbhbdev-next` is the destination for everything in or planned for the Python command-line tool. That includes agent commands, hooks, executable wrappers, and the prototype loops. Business rules live in Go domain packages and remain there when Temporal takes over scheduling and retries. Python stays for analytics and data science. The first Go release provides root help and `--version` alongside Python. A test-only fixture verifies hook dispatch. A later release adds four proposed read-only leaves. `version view` identifies the build, `config show` explains where a setting came from, `config check` validates the files and `repo view` proves an authenticated, quota-controlled read. Decision, including scope and maintainability

## Decisions for tbhb

None for the skeleton release. File the leaf and vocabulary issues for the later release after reviewers approve the revised command tree.

## Already decided

- Put the binary in `factory/cli/cmd/tbhbdev-next`, command leaves in `internal/cmd/<namespace>/<command>` and shared configuration in `factory/config`. Use `gh`'s constructors, Cobra/pflag, `koanf`, and `charmbracelet` terminal libraries. Keep interfaces between commands, business rules and external systems from the first PR. Keep binary-only code internal. Reusable packages start in `factory/x` and graduate into one `factory/support` module. Decision · [Reference CLIs](A-reference-clis.md)
- Finish in-flight Python issue commands that the loops use. Stop Python command-layer restructuring and drop the Python issue-package move. Use its survey as the Go port inventory. Each port preserves its caller's input, streams, and status. [Port map](I-port-map.md) · [Exit contracts](C-output-and-errors.md)
- Wrap `google/go-github` and `go-git` behind interfaces declared by the domain. Enforce imports more strictly than `gh` or `glab`. Write properties before code, fuzz incoming data, run built binaries, and check loop models against code. Cache deterministic checks in Bazel. Run mutation nightly. [Boundaries](J-boundaries.md) · [Testing](L-testing.md) · [Adapters](N-adapters.md)

Config uses plain Go `Validate` methods and a cached CUE parity test. Issue, review, loop and docs front-matter schemas keep CUE. Commands that need its runtime invoke a separate helper. [Validation](D-validation.md) · [Startup gate](F-telemetry-and-startup.md)

## Proposal

| Choice | Undo |
| --- | --- |
| Use the vanity prefix `go.tbhb.dev/tbhbdev/factory` for the three new modules so a repository host change preserves public imports. | Before first publication, switch declarations and consumers to the GitHub prefix used by the existing modules. After publication, migrate consumers as a module-path change. [Modules](E-modules-and-bazel.md) |
| Map typed outcomes once per command class. New result commands use 0/1/2/4. A port keeps its existing protocol. | Revise the mapping and compatibility fixtures together. Version or migrate callers before changing a released status. [Output](C-output-and-errors.md) |
| Put experimental packages in a third, separately versioned workspace module at `factory/x`. | Move a qualifying package and its consumers to factory/support and remove the x copy. [Shared packages](K-experimental-packages.md) |
| Call system `ssh` through the command runner first to honor operator SSH configuration. | Use the same operation with a native SSH adapter after parity tests cover its required configuration. [Adapter tests](M-test-doubles-and-models.md) |

## How it works

The bootstrap builds and installs a separate Go executable while the Python entry point serves existing callers. The later release’s commands exercise the shared configuration loader, the output formats, and a GitHub read through the quota adapter. The port map and compatibility tests guide later changes.

## Risks and unknowns

| Risk | Evidence | Mitigation |
| --- | --- | --- |
| Go module checks need to resolve published sibling modules. | Unverified for the new module paths. | Test the first sibling import in Bazel and with the public proxy. |
| The Go binary must meet the startup budget across both platforms. | New startup gate for this binary. | Measure the release binary and the hook fixture on Linux and macOS. |

## Plan

1. After design review, land `docs/standards/standards.md` first, then the other standards. Stage the Go brief sections and review lens. Use generic live briefs until the frozen-tree evaluation passes. Bootstrap the three modules, isolate Python CI, and prove published sibling imports. Publish the `factory/cli/v0.1.0` skeleton. The later release waits for the [four command leaves](B-commands-and-tests.md) and the vocabulary check. Verify install, upgrade, rollback, and the authenticated read before bundling that release into Python-launched runs. [Epic and dependencies](H-bootstrap-epic.md)
2. Port each inventory group in caller-sized changes. Start each with protocol fixtures and domain properties. Port the loops as explicit state transitions and replay their traces. Move orchestration to Temporal when its workflow is ready. [Port map](I-port-map.md) · [Model replay](M-test-doubles-and-models.md)
3. Move quota reservation and self-install into Go. Switch hooks, wrappers, and the `tbhbdev` entry point after their callers pass compatibility tests.
4. Retire the Python command-line tool once only the analytics and data-science workloads remain. [Quota and GitHub](N-adapters.md) · [Install](G-release-and-install.md)

Repository paths in this design refer to `tbhbdev` at `ec917d3c48cf` on `origin/main` unless a survey or reference checkout names its own revision. The appendices distinguish source behavior from work proposed for the Epic.

## Appendices

| Work | Design |
| --- | --- |
| Package homes, graduation, and test support | [Import rules](J-boundaries.md) · [Package owners](K-experimental-packages.md) |
| Configuration model, loader, and validation choice | [Configuration](D-configuration.md) · [Validation benchmarks](D-validation.md) · [Eight-layer standard](D-config-sources.md) · [Environment reference](D-environment.md) · [Run environment](D-run-environment.md) |
| Output for people and agents | [Engineering standards](Q-standards.md) · [Standards for terminal and command output](Q-ux-standards.md) · [Mode and errors](C-output-and-errors.md) |
| Testing, lint, and launch | [Fakes and time](M-test-doubles-and-models.md) · [Custom rules](E-custom-lint.md) · [Run bundle](G-release-and-install.md) |
| Go build, review and CI-fix briefs | [Template sections and review lens](R-go-briefs.md) |
| Python paths and proposed Go names | [Command tree](S-command-tree.md) · [Nouns, verbs and tree check](S-command-vocabulary.md) · [Port owners](I-port-map.md) · [Issue, review, and repository commands](S-issue-review-and-repository-commands.md) |
| Budgets, tooling, and delivery | [Startup](F-telemetry-and-startup.md) · [Tests](L-testing.md) · [Epic](H-bootstrap-epic.md) · [Delivery](H-bootstrap-delivery.md) · [Checks and command-line architecture](H-bootstrap-checks.md) · [Briefs, tooling, and packages](H-bootstrap-tooling.md) |
| Follow-up proof tooling | [Lean proof test](P-lean-rule-issue.md) |
| Dependency publication | [Tag writers and pins](O-tags-and-pins.md) |
