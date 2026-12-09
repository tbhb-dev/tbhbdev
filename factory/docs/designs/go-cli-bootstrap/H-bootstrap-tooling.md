---
type: Design Appendix
title: Bootstrap briefs and tooling
description: Stage the review briefs, test tools and shared packages for the Go bootstrap.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Bootstrap briefs and tooling

[Design overview](README.md)

<!-- cspell:words analysistest configtest errortype fsys gopls nilaway processtest sshtest testkit testscript -->

These rows continue the [bootstrap Epic](H-bootstrap-epic.md). DOC1 supplies the shared docs schema.

## Follow-ups to completed issues

D1a is complete. The design-report job in `.github/workflows/ci.yml` appends the same Markdown it uploads to the step summary. [PR 1413](https://github.com/tbhb-dev/tbhbdev/pull/1413)

| Issue | `blocked_by` | Touches and verification |
| --- | --- | --- |
| S0b. Enforce the standard | [S0, DOC1] | Put `enforced_by` on each rule in CUE. Derive TEMPLATE, WRITING, and REVIEW from S0. Test missing and orphan checks, prose-only rules, retired IDs and inline exceptions with IDs and reasons. |
| D1b. Attach the report to reviews | [D1] | In the review launcher, attach the matching artifact diff to generic and Go briefs in both initial and delta rounds. Test a known diff and a missing artifact. [Review brief](R-go-briefs.md) |
| D1c. Count inline exceptions | [D1, S0] | In `lib/rules/lint/private/design_report`, count inline exceptions by rule ID. Check base and head on a fixture with two IDs and a repeated exception. |

## Stage and test the briefs

| Issue | `blocked_by` | Touches and verification |
| --- | --- | --- |
| B1. Stage Go loop sections | [S1, S2, S3, S4, S5, S6] | Loop scripts and three templates. Default off. Test generic live output and opt-in Go-only, mixed and non-Go selection with exact page paths and Bazel labels. |
| B2. Stage Go review lens | [S1, S2, S3, S4, S5, S6] | Add `prompt_data/go.txt` and opt-in selection in the Python review renderer. Verify no live lens by default and one set of review instructions per eligible evaluation review. |
| B3. Test and activate | [B1, B2, 16, 12a, T2, T3, U1, T6] | In the evaluation tool, score both arms on the frozen tree and ablate sections. Activate only on a passing comparison. Rerun on standard or template changes. [Tasks, scores, and gate](R-go-briefs.md) |

## Test tooling and shared packages

| Issue | `blocked_by` | Touches and verification |
| --- | --- | --- |
| T1. Modern Go rule | [] | Add `go_fix_test` to the Go rules. Run pinned `go fix -diff ./...` on a declared scratch module. Reject outdated code, accept the modern fixture, and verify inputs remain free of diagnostics. |
| T1a. Modernize agent-capacity | [T1] | Fix this module and pass its cached go-fix and race-enabled tests. |
| T1b. Modernize event-gateway | [T1] | Fix this module and pass its go-fix and gateway tests. |
| T1c. Modernize `github-metrics` | [T1] | Fix this module and pass its Go modernization and metrics tests. |
| T2. Error type analysis | [] | Keep root `nogo` vet. Add `errortype` with a good error and a rejected pointer/value mismatch. Enable optional checks individually against the tree. |
| T3. Nil analysis | [T2] | Pin `nilaway` in root `nogo`. Compile with both analyzers. Accept a checked pointer and reject a reachable nil dereference. |
| T4. Shared test kit | [4, 6] | Publish `factory/support/testkit` with isolated `HOME`, terminal, and `testscript` helpers. Allow the directory import where tests use it. `Depguard` on non-test files and Bazel `testonly` reject production use. Prove both cases. |
| T4a. Config fixtures | [9] | Put synthetic snapshot builders in `factory/config/configtest`. Accept an external test and reject a production import. Include in the next config tag. |
| T5. Nightly race stress | [4] | Select changed Go tests and their dependents, repeat with race, and cache bypass. Preserve a planted flaky log and skip PR events. |
| T6. Deterministic budgets | [12a, 19, 21] | Commit per-platform first-build baselines. Gate dispatch imports, linked init, hot allocations on 12a’s test-only hook path, and no calls to a provider before dispatch, and release asset bytes. Plant one regression per gate. [Measurements](F-telemetry-and-startup.md) |
| T7a. Registered environment reads | [U2, T3] | Add the root `nogo` analyzer and `analysistest` fixtures. Reject aliased, runtime unregistered, and domain reads. Accept a registered binding and an unrelated local method. Prove the compile fails. |
| T7b. Explicit golden updates | [4] | Add the Go rule directory and valid/invalid cases. Use existing `ast_grep_test`, then `ast_grep_lint` on Go tests with a clean-scan `sh_test`. Reject a true update default, accept false. [Targets](E-custom-lint.md) |
| T8. Check sleeps in Go tests | [4, S2] | Reject `time.Sleep` outside a `synctest` bubble. Check a failing bare sleep, a passing bubble and an inline rule exception with a reason. |
| U1. Command and UX test kit | [12] | Walk a fixture Cobra tree. Reject excess depth, duplicate operations, and conflicting flags. Test a typo suggestion with zero execution, help/stream golden files, parseable JSON, idle stdin, replay and dry-run. |
| U1b. Check released vocabulary (**file later**) | [U1, 12b, 13, 17] | Walk the real tree and compare each released leaf’s help, flags, status, streams, JSON and closed-stdin timeout with the [reviewed inventory for the later release](S-command-vocabulary.md). |
| U2. Generate the config reference | [8, S6] | Generate the environment table from the registry. Check defaults, types, owners, secret flags and Python names including constants and filtered names. Fail on stale output, schema keys without a reader, or reads outside the schema. Track planned port bindings explicitly. |
| X1. Process runner | [4, 6] | Publish `support/process` and `testonly` `processtest`. Run a controlled child, preserve exit and cancellation and record `argv` and streams with the fake. Verify the tag before issue 15. |
| X2. Rooted file access (**file later**) | [4, 6] | File with the first port that needs `x/fsys`. Prove a permitted read and a refused escape under a real temporary directory. Publish the tested API and adjacent fake. |
| X3. SSH through process (**file later**) | [X1] | File with the first SSH port. Test `x/ssh` with the recording runner for exact options and status. Permit only the ssh-to-process edge and publish with `sshtest`. |

Graduate a package to `factory/support` with its first qualifying Chore. Require two consuming modules, API docs and examples, a passing mutation score, removal of the x copy and a standalone build against the new tag. Defer `PGO` until profiling finds a CPU-bound command. The separate `gopls` `MCP` navigation spike belongs to agent configuration.
