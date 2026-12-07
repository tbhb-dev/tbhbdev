---
type: Design Appendix
title: Tag writers and dependency pins
description: Publish nested modules and test pins against the tags reachable from the build commit.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Tag writers and dependency pins

[Design overview](README.md)

At `ec917d3c48cf`, `.github/workflows/release-event-gateway.yml` writes annotated subdirectory tags on main. Its comments describe protection for that prefix. They don't establish protection for any new prefix. No existing module in `go.work` requires a workspace sibling. Treat the first import as an integration proof. [Modules](E-modules-and-bazel.md)

| Prefix | Proposed sole writer and trigger |
| --- | --- |
| `factory/config/v*` and `factory/x/v*` | A module-release workflow on main tags the reviewed commit that changes publishable module sources or dependency metadata. For config the owner enables first publication after the shared parity fixtures pass. Tag that accepted revision v0.1.0. For x, wait for its first usable package. Issues 11, T4 and X1 each publish the next x patch tag in merge order. Issue 12 pins the tag containing all three. Serialize per prefix. Ignore docs, scaffolding, and unrelated commits. If source changes arrive close together, reconcile eligible main commits in order. |
| `factory/cli/v*` | A separate command-line release workflow accepts an operator dispatch with explicit version and full commit. Verify the commit belongs to reviewed main, checks passed and the pin check is fresh. Create the annotated tag and build the draft in that same workflow. A Python-only merge can't trigger a command-line release. [Release](G-release-and-install.md) |

Give each writer a narrowly scoped release identity. The administrator configures tag rulesets for creation, update and deletion on the three patterns before enabling the protected writer environment or running first publication. Restrict creation bypass to the appropriate release identity, keep its credential only in the protected writer environment and forbid tag movement or deletion. Verify an ordinary writer fails and the authorized workflow creates its intended tag. don't assume a workflow name alone enforces a ruleset. Reuse a tag only when it peels to the same commit. Retry a partial publication without allocating another version.

## Publish before importing

The vanity worker owner deploys one `tbhbdev` repository mapping, then checks the discovery prefix, each module, and a nested package. The tag writer verifies the published module zip and checksum from an empty cache with `GOWORK=off` and waits for the tagged package to resolve on pkg.go.dev. Only then may the consumer depend on its API. Batch related schema fields with their parity fixtures into one config release. Put command-line use of the new fields in the following pin bump. Apply the same order to x. This costs a second PR for a new public API. Ordinary command changes stay in the command-line module. See `factory/go-vanity/src/vanity.ts`, `factory/go-vanity/e2e/check.test.mjs` and `lib/rules/go/private/go_mod_scan.bzl` at `ec917d3c48cf`.

## A cached test with a fresh input

1. At PR, merge-group and release selection, fetch full history, and the protected tags. For each required sibling, peel tags matching the exact module prefix, discard commits outside the tested commit's ancestry and select the largest allowed semantic version. Compare versions numerically. A tag lookup failure or an incomplete history fails selection.
2. Write that sorted module/version/peeled-commit manifest into a declared Bazel input before the test runs. The cached `go_test` compares the result with the consumer's `go.mod`. Require the selected version and committed sums. Reject local replacements. Run offline without consulting `.git` or reading the clock. Regenerate the manifest even for the same source commit hash so a newly visible tag changes the action key. For release, also require the sibling's released sources to match the selected tag. This closes the merge-to-tag window.
3. After indexing, the module writer opens or refreshes a pin-bump PR for each existing direct consumer, including config if it imports x. Refresh `go.sum`, Bazel proxy declarations/lock as needed and run isolated checks. The first import introduces its own pin. Consumers with stale pins can't release until the bump merges. Rerun the same selection on the candidate merge commit.

Test with a local Git history containing annotated v0.1.9 and v0.1.10, a higher tag on an unmerged branch, an untagged source change and a late tag on the same commit. Exercise current, stale, missing and wrong-prefix pins. The tag lookup belongs to the workflow, while the comparison uses the test wrapper in `factory/go.bzl` at `ec917d3c48cf`.
