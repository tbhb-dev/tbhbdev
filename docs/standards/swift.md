---
type: Standard
id: swift
practice: software-development
title: Swift standard
description: Set the language mode, compiler flags, formatter, and linter for first-party Swift code.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift standard

## Purpose

Set the language mode, compiler flags, formatter, and linter for first-party Swift code. Stable rule IDs (`swift-NNN`) let reviews and checks cite the same obligation as wording evolves.

## Scope

This standard applies to any Swift package or app in this repository or in another first-party tbhb-dev repository. The factory iOS and macOS apps are the first examples. Pages for [layout](swift-layout.md), [testing](swift-testing.md), [UI](swift-ui.md), [security](swift-security.md), [observability](swift-observability.md), and [performance](swift-performance.md) cover the rest.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-001` | `must` | Compile Swift in Swift 6 language mode through `swift.enable_v6`. | Data-race checks run at compile time. | Pull request review until the gate merges |
| `swift-002` | `must` | Treat compiler warnings as errors. | A warning that doesn't fail the build goes unread. | Pull request review until the gate merges |
| `swift-003` | `must` | Enable the `ExistentialAny` upcoming feature. | Each use of a protocol as a type states that it is an existential. | Pull request review until the gate merges |
| `swift-004` | `must` | Leave default `MainActor` isolation off. | Default isolation hides the global-state diagnostic that the strict build relies on. | Pull request review |
| `swift-024` | `must` | Format Swift with `swift-format` from a pinned swift.org toolchain. Use SwiftFormat only if the formatter spike fails. | One pinned formatter gives the same output on every machine. | Pull request review until the gate merges |
| `swift-027` | `must` | Run SwiftLint with every opt-in rule enabled except a recorded list, each with a reason. | A reviewed list of exceptions keeps the linter strict by default. | Pull request review until the gate merges |
| `swift-028` | `must` | Enable the `MemberImportVisibility` upcoming feature. | A member is visible only through a module that the file imports. | Pull request review until the gate merges |

### Retired IDs (never reused)

None.

## How it's checked

Reviewers check each change against the rules and cite the rule ID in each finding. A rule that names a planned gate uses pull request review until that gate merges.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Swift layout standard](swift-layout.md)
