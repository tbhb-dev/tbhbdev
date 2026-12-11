---
type: Standard
id: swift-performance
practice: software-development
title: Swift performance standard
description: Set how Swift code measures performance and gates it.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift performance standard

## Purpose

Set how Swift code measures performance and gates it. Stable rule IDs (`swift-performance-NNN`) let reviews and checks cite the same obligation as wording evolves.

## Scope

This standard applies to any first-party Swift project. See the [Swift testing standard](swift-testing.md) for test frameworks and the [efficiency standard](efficiency.md) for general rules.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-performance-001` | `must` | Measure a performance claim with an `XCTest` performance test before and after the change. | A measurement shows what a change costs or saves. | Pull request review |
| `swift-performance-002` | `must` | Never gate a pull request on a wall-clock timing. | A gate must give the same result on a rerun. | Pull request review |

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
- [Efficiency standard](efficiency.md)
