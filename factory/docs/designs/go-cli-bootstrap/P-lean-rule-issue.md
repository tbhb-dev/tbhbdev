---
type: Design Appendix
title: Follow-up issue for a Lean proof test
description: A separate rules change to enable checked Lean proofs for later ports.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Follow-up issue for a Lean proof test

[Design overview](README.md)

**Owner:** formal rules maintainer. **Delivery:** one PR outside the bootstrap Epic. **Prerequisite for:** the first port that relies on a Lean proof.

## Outcome

Provide a pinned Lean toolchain and a cached `lean_check_test` with declared proof sources and imports. Expose it alongside the other formal rules. At `ec917d3c48cf`, the `lib/rules/formal` tree provides `tla/defs.bzl`, `alloy/defs.bzl` and `gft/defs.bzl`. It has no Lean rule.

## Verification

A fixture theorem builds in the sandbox with networking off after toolchain fetch. Change a hypothesis so the theorem fails and check rejection with `expect_failure_test` from `lib/rules/testing/defs.bzl` at the same revision. Include a fixture whose local imported theorem changes so the dependent check reruns.

A later loop port names the invariant and its correspondence to the Go transition before depending on this rule. [Testing and replay](M-test-doubles-and-models.md)
