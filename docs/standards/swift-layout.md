---
type: Standard
id: swift-layout
practice: software-development
title: Swift layout and build standard
description: Build every Swift project with Bazel and set its target floor and layering.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift layout and build standard

<!-- cspell:words xcodeproj -->

## Purpose

Build every Swift project with Bazel and set its target floor and layering. Stable rule IDs (`swift-layout-NNN`) let reviews and checks cite the same obligation as wording evolves.

## Scope

This standard applies to any Swift package or app in this repository or in another first-party tbhb-dev repository. See the [Swift standard](swift.md) for language rules and the [Bazel standard](bazel.md) for build rules.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-layout-001` | `must` | Build each Swift project with Bazel through `tbhb_rules_swift`. | One build graph builds, tests, and lints every project. | Pull request review |
| `swift-layout-002` | `must` | Commit no `.xcodeproj` and no `Package.swift`. The checked-in generated backend client package `TbhbdevBFFClient` is the one exception. | A second build description drifts from Bazel. | Pull request review |
| `swift-layout-010` | `must` | Target iOS 17.0 and macOS 14.0 as the floor. An app may raise its own target. | A shared floor lets shared libraries use the same APIs. | Pull request review |
| `swift-layout-016` | `must` | Enable the `rules_swift` layering checks. | A target that imports a module it doesn't declare fails the build. | Pull request review until the gate merges |

### Retired IDs (never reused)

None.

## How it's checked

Reviewers check each change against the rules and cite the rule ID in each finding. A rule with a planned gate uses pull request review until that gate merges.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Swift standard](swift.md)
- [Bazel standard](bazel.md)
