---
type: Standard
id: swift-ui
practice: software-development
title: Swift UI standard
description: Set the structure and accessibility checks for SwiftUI code.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift UI standard

## Purpose

Set the structure and accessibility checks for SwiftUI code. Stable rule IDs (`swift-ui-NNN`) let reviews and checks cite the same obligation as wording evolves.

## Scope

This standard applies to SwiftUI code in any first-party iOS or macOS app. See the [Swift testing standard](swift-testing.md) for test frameworks.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-ui-001` | `must` | Put view code that the iOS and macOS apps share in the shared library. | One copy of a view can't drift between apps. | Pull request review |
| `swift-ui-016` | `must` | Run `performAccessibilityAudit()` in an `ios_ui_test` for each app screen. | The audit finds missing labels and low contrast. | Pull request review until the UI test spike passes on the hosted image |

### Retired IDs (never reused)

None.

## How it's checked

Reviewers check each change against the rules and cite the rule ID in each finding. A rule that names a planned gate uses pull request review until that gate merges.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Swift standard](swift.md)
- [Swift testing standard](swift-testing.md)
