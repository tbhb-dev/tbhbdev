---
type: Design Appendix
title: Bootstrap design checks and command-line architecture
description: Pair each design check and command-line architecture section with the code it describes.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Bootstrap design checks and command-line architecture

[Design overview](README.md)

<!-- cspell:words apidiff hotspots rdeps -->

The IDs continue the [Epic](H-bootstrap-epic.md). Each row includes BUILD targets and fixtures.

| External blocker | Repository documentation issue | Filing slug |
| --- | --- | --- |
| DOC1 | Epic 1 (shared documentation schema and macros) | `epic-shared-documentation-schema-and-macros` |
| DOC3 | Epic 3 (root C4 workspace) | `epic-root-c4-workspace` |

Use these slugs to register the two documentation epics or resolve their existing issue references before filing their dependents. S0b, S7, and A14 use DOC1 in `blocked_by`. A13 uses DOC3, and D8 uses A13.

[Briefs, test tooling, and shared packages](H-bootstrap-tooling.md)

| Issue | `blocked_by` | Touches and verification |
| --- | --- | --- |
| S7. Adopt the shared docs schema | [S0b, S1, S2, S3, S4, S5, S6, DOC1] | Run `standards_docs`, Vale and links on all eight standards and the index. Verify per-rule enforcement in the shared CUE schema and a clean regeneration. |

## Design checks after the first packages

D1 restored the Python report. Report base and head for each metric. After a metric is stable for a week of PRs, gate regressions against base in a cached Bazel test. Keep the nightly history report advisory. U2 owns config usage parity.

| Issue | `blocked_by` | Touches and verification |
| --- | --- | --- |
| D2. Go design report | [D1, 9] | Use `go/packages` to feed Go packages into the existing report. Compare Python and Go fixtures for shared metrics and a known base/head change. |
| D3. Package layers | [D2] | Report instability, abstractness and distance from the main sequence per package with its go-arch-lint layer. Check a graph with known counts and distances. |
| D4. Command import depth | [D2, 12] | Report the longest import path from a command to a domain package. Test a branched fixture with a known deepest package. |
| D5. Exported API changes | [D2] | Run `apidiff` for `factory/config` and, from its first release, `factory/support`. Exercise both module paths in fixtures. Distinguish additions from a breaking signature change. |
| D6. Consumer interfaces | [D2] | Limit consumer-owned interfaces to five methods. Require a test double when one concrete type provides the interface. Reject each violation, accept a hand fake and check generated fakes are for third-party interfaces. |
| D7. Dependency weight | [D2, 21] | Budget direct and transitive counts from `go mod graph` and linked binary size per module using a fixture binary for libraries. Check a new dependency has a justification line in the PR. |
| D8. Docs drift | [D2, A13] | Compare root Structurizr containers to module and subsystem directories, and go-arch-lint components to the building blocks in the arc42 view. Report missing and stale entries on both sides in fixtures. |
| D9. Go test reach | [D2] | Query reverse dependencies with `bazel query rdeps` and count Go tests reached per package. Check the count with two fixture tests that use the same dependency. |
| D10. Change coupling and hotspots | [D2] | From Git history rank files across packages changed together and churn times complexity. Test the order on a short history. Publish nightly without gating. |
| D11. Go package budgets | [D2] | Load packages with `go/packages`. Count code lines across files and exported identifiers with `go/ast`. Ratchet each package against its baseline toward 2,000 code lines and 40 exports. Move code between files in a passing fixture and reject growth preceding either limit. |

## Architecture documentation

The Go plan delivers the first subsystem set in the docs design’s Epic 4. File one issue per section under `factory/docs/architecture/cli/`. Use the twelve numbered filenames in the layout. Each section lists its source pages. On merge, replace the source text in the design with a link to the merged section. Until the repository has the DOC1 checks, check only Vale and links. Then gate section changes with `arc42_docs`. File A13 with DOC3’s issue reference in `blocked_by`.

| Issue | `blocked_by` | Section and verification |
| --- | --- | --- |
| A1. Introduction and goals | [1] | Open the section index. Describe the users and goals of `tbhbdev-next` and identify its three module roots. [command-line tool references](A-reference-clis.md) |
| A2. Constraints | [2, 4] | Describe the module and CI constraints, including coexistence with Python. Match the affected-label and module checks. [Modules and Bazel](E-modules-and-bazel.md) |
| A3. Context and scope | [16] | Show agents, operators, and GitHub around the Go command-line tool. Trace one authenticated request to the external API. [Worked command example](B-commands-and-tests.md) |
| A4. Solution strategy | [12a, 16] | Trace the Python-to-Go port through class dispatch, Go domain logic, and the repository reader. Match each port boundary to its caller contract. [Port map](I-port-map.md) |
| A5. Building block view | [12c, 16] | Show command, domain, adapter, config, and shared packages. Match their edges to go-arch-lint and identify the C4 components for A13. [Boundaries](J-boundaries.md) · [Shared packages](K-experimental-packages.md) |
| A6. Runtime view | [12a, 11] | Trace request, dispatch, response and exit through root version output and the 12a hook fixture. Compare streams and status to the fixtures. [Output and exits](C-output-and-errors.md) |
| A7. Deployment view (**file later**) | [25] | Trace release, verified install, rollback and per-run transfer against the four assets and installed stamps. [Release and install](G-release-and-install.md) · [Tags and pins](O-tags-and-pins.md) |
| A8. Crosscutting concepts | [12c, U2] | Follow one setting through the eight layers to its typed value and origin. Check against loader golden files and the generated environment reference. [Configuration](D-configuration.md) · [Sources](D-config-sources.md) · [Environment](D-environment.md) · [Run settings](D-run-environment.md) |
| A9. Architecture decisions | [10] | Record why validation uses Go methods at runtime and CUE in the parity test. Link the decision to the measured alternatives and parity fixtures. [Validation costs](D-validation.md) |
| A10. Quality requirements | [20, T5] | Build the quality tree from startup and reliability goals. Pair each scenario with its budget or test and check the first nightly results. [Startup](F-telemetry-and-startup.md) · [Testing](L-testing.md) · [Test doubles and models](M-test-doubles-and-models.md) |
| A11. Risks and technical debt | [15, 16] | Describe the temporary Python quota bridge, its failure modes, and the condition for retiring it. Check the refusal cases against the adapter fixtures. [Quota during the parallel track](N-adapters.md) |
| A12. Glossary | [12a] | Define command class, hook, wrapper and result using the class-dispatch fixtures. [Command vocabulary](S-command-vocabulary.md) |
| A13. command-line tool C4 workspace | [A5, 12c, 16, DOC3] | Add `workspace.dsl` extending the root workspace. Show A5’s Go components and allowed edges in the component view. [Boundaries](J-boundaries.md) · Workspace layout |
| A14. Adopt the arc42 checks | [A1, DOC1] | Wire DOC1’s `arc42_docs` alongside S7’s standards adoption. Apply its page checks to merged sections as they land. Verify layout across all twelve sections and the rendered command-line tool workspace when the set is complete. Macro checks |

Fold the relevant `factory/cli/docs/design/` material into sections 2 (Python constraint), 4 (port) and 11 (risk). These are the only sections that cover the Python command-line tool. Remove that material when the port ends.
