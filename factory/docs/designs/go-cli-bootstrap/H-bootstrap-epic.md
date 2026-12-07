---
type: Design Appendix
title: Bootstrap epic
description: Land standards, briefs and checked Go modules one pull request at a time.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Bootstrap epic

[Design overview](README.md)

<!-- cspell:words forbidigo stdlib -->

After approval file the remaining rows across H through H4 except **file later**, which await the settled tree or a consuming port. Lists give direct blockers. Repository rows include tests and BUILD changes in one PR (400 code lines, 1,500 raw). File plan records for loop tooling issues B1, B3, and D1b so their blockers resolve. Use generic briefs through B3. [Delivery](H-bootstrap-delivery.md) · [Checks and command-line arc42 sections](H-bootstrap-checks.md)

Issue 25 closes on four reproducible v0.1.0 assets with checksums, installed on every agent host and used in every Python-launched run.

## First standards and review evidence

Index each standard on merge. Check headings, links, and rule IDs. [Standards and checks](Q-standards.md)

| Issue | `blocked_by` | Touches and verification |
| --- | --- | --- |
| S0. Standard for writing standards (already filed) | [] | Add the six required headings and permanent rule IDs to `docs/standards/standards.md`. Link it once from `docs/README.md`. Verify the diff touches only those two files. Filed issue |
| S1. Go and boundaries | [S0] | Add `go.md` and `go-boundaries.md`. Test allowed and forbidden edges per module and map each size limit to its check. |
| S2. Testing | [S0] | Add `go-testing.md`. Trace safety and liveness properties, fake, and time rules to checks. |
| S3. Performance | [S0] | Add `go-performance.md`. List each budget's input, margin, and job. |
| S4. Human UX | [S0] | Add `ux-cli-human.md`. Match help, flags, errors, and accessibility rules to U1 fixtures. |
| S5. Agent UX | [S0] | Add `ux-cli-agent.md`. Trace mode, status, schema, replay and dry-run rules to tests. |
| S6. Configuration | [S0] | Add `configuration.md`. Match the eight layers, permissions and origins to golden files and each environment name to its owner. |
| D1. Restore the design report (already filed) | [] | Change only `.github/workflows/ci.yml` and `factory/cli/tests/integration/test_ci_workflow_io.py`. The PR-only `@tbhb_rules//lint/private/design_report` Bazel job uploads `design-report.md` as artifact `design-report`. Verify the integration suite passes and `conclusion` omits the job. Filed issue |

[Standards and report follow-ups, brief staging, and test tooling](H-bootstrap-tooling.md)

## Modules and discovery

| Issue | `blocked_by` | Touches and verification |
| --- | --- | --- |
| L0. Sibling module sources (already filed) | [] | Reuse the rules Chore. Require its two-module arch, vulnerability, branch, and mutation fixture on main. |
| L1. Scope `golangci` to its module | [L0] | Extend the sibling fixture. Check library and test findings under each module’s config and an empty sibling contribution to the consumer report. [Aspect change](E-modules-and-bazel.md) |
| 2. Isolate Python coverage | [] | Test the CI selector on Go-only, Python, mixed, and broad affected labels. A Go edit that affects root `repo_files` must still skip Python coverage. |
| 1. Checked module roots | [2, T1] | Add workspace modules, owners, READMEs, proxy declarations, arch configs, minimal binary and `//factory/cli/go_checks`. Pass three arch and three go-fix targets, reject an illegal edge, and preserve Python labels. |
| 3. Register vanity discovery | [] | Worker tests cover the prefix, each module, and nested packages. Verify deployed staging and production discovery. |
| 4. Complete module checks | [1] | Add module lint configs, three file baselines (`max-module-lines = 400`, `max-test-lines = 800`), generated attributes, and lock inputs. Run the six [boundary fixtures](J-boundaries.md), depguard/forbidigo, format, tidy, scan, vulnerability, and command-line `deadcode`. Verify test coverage and a clean Gazelle rerun. |
| 5. Nightly mutation, fuzz, and advisory refresh | [4] | Schedule the module targets. Discover fuzz targets, preserve reduced failures and record the first mutation, timed fuzz, and live advisory runs. PRs skip them. |
| 6. Publish module tags | [1, 3] | Rehearse first/next protected config and x tags, docs-only skip, unauthorized refusal and same-commit retry. |
| 7. Check and bump sibling pins | [6] | Add tag manifest, cached comparator, and updater. Test numeric order, divergent history, late tags, stale sums, and duplicate events. Build from the zip and block untagged release sources. [Tag order](O-tags-and-pins.md) |

## Config and first commands

| Issue | `blocked_by` | Touches and verification |
| --- | --- | --- |
| 9. Pure model and restricted keys | [4] | Add config constructor, origins, paths, schema, secret and layer-4 allowlist. Test defaults, strict types, ranges and cross-field errors. |
| 9a. Legacy operator settings | [9] | Register op, connect, `admin`, and analytics tables. Check Python defaults, migrations and key/reader coverage. |
| 9b. Legacy run settings | [9] | Register agent, `gh_budget`, harness, and scan tables. Check nested settings, migrations, and coverage in both directions. |
| 8. Discover worktrees and load settings | [9, 9a, 9b] | command-line tool stdlib resolver in `internal/adapters/worktree` and `factory/config/load`. Pass plain paths and a restriction bit. Compare discovery with Git and load all eight layers against the real model. Test origins, forbidden and shadowed keys, `XDG`, arrays, and file errors. [Fixtures](D-config-sources.md) |
| 10. Prove reader and schema parity | [8, 6] | Compare Go methods with CUE and Python reader fixtures. Publish config after parity. Verify checksum, clean proxy download, and version index. |
| 11. Output and errors | [4, 6] | Test x/errs and x/output markers, streams, terminal precedence, exit classes, and redaction. Publish x and verify tag, zip, and index. |
| 12. Root and binary skeleton | [7, 11, T4, X1, L1] | Wire main, Factory and internal/e2e to published x. Test cancellation, invalid flags, root help and `--version --json` with broken config. |
| 12c. Bind the config loader | [10, 12] | Pin config and connect the resolver to the loader for work commands. Verify the local Bazel edge, standalone zip and golden worktree origins through the Factory. |
| 12a. Class dispatch and hook fixture | [12c] | Classify before parsing. Create the test-only `tbhbdev-next-e2e` main and link its hook through the production input, dispatch, and invocation path. Check fixed stdin, exact response/status and untouched wrapper `argv`. |
| 12b. Version leaf (**file later**) | [12] | Check both help forms and version JSON against the linked stamp. |
| 13. Config inspection (**file later**) | [12c] | Wire both leaves to the Factory snapshot. Test origins, masks, and offline failures. Check Gazelle’s sibling edge, standalone build, lint, arch, pin, and package checks. |

## Parallel width

The widest layer has **39** of the 83 start-now issues. Its members are 5, 20, 21a, 25a, A2, A3, A4, A6, A8, A9, A11, A12, A14, D1a, D1b, D1c, D3, D4, D5, D6, D7, D8, D9, D10, D11, S0b, S1, S3, S4, S5, T1a, T1b, T1c, T4a, T5, T7a, T7b, T8, and U1. None depends on another, and 39 chains cover the graph. Set `wip` and `awaiting_max` to 39 at filing. Recompute both after adding issues. Shared PR and account limits still apply. Plan limits
