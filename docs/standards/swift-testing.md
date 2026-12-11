---
type: Standard
id: swift-testing
practice: software-development
title: Swift testing standard
description: Specify the frameworks, targets, and coverage that Swift tests use.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift testing standard

## Purpose

Specify the frameworks, targets, and coverage that Swift tests use. Stable rule IDs (`swift-testing-NNN`) let reviews and checks cite the same obligation as wording evolves.

## Scope

This standard applies to new and changed tests for any first-party Swift project. See the [Swift standard](swift.md) for the compiler flags that tests share.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-testing-001` | `must` | Write unit and integration tests with Swift Testing. | One framework gives macros and parallel runs by default. | Pull request review |
| `swift-testing-002` | `must` | Write UI and performance tests with `XCTest`. | Swift Testing doesn't cover those test kinds. | Pull request review |
| `swift-testing-003` | `must` | Keep Swift Testing and `XCTest` tests in separate files. | Each file then uses one framework's assertions. | Pull request review |
| `swift-testing-006` | `must` | Test library code in a `swift_test` that runs without an app host. | A host-free test boots fast and runs on any runner. | Pull request review |
| `swift-testing-007` | `must` | Give each library an AddressSanitizer test target. | Memory errors fail a test. | Pull request review |
| `swift-testing-008` | `must` | Give each library a ThreadSanitizer test target. | Data races fail a test. | Pull request review |
| `swift-testing-009` | `must` | Produce a coverage report for each library test. | A report shows what the tests miss. | Pull request review |
| `swift-testing-010` | `must` | Cover every line, function, and region. Add branch coverage when Swift emits branch regions. | A gap in coverage marks code that no test runs. | Pull request review, because Bazel coverage for `swift_test` is empty today |
| `swift-testing-016` | `must` | Don't add snapshot tests until a shared SwiftUI component library exists. | A snapshot of an app screen breaks on unrelated change. | Pull request review |
| `swift-testing-017` | `must` | Once that library exists, snapshot only its components with `swift-snapshot-testing`, and keep references in the Bazel `runfiles` tree. | The test reads the references from its `runfiles` tree. | Pull request review |

### Retired IDs (never reused)

None.

## How it's checked

Reviewers check each change against the rules and cite the rule ID in each finding. A rule with a planned gate uses pull request review until that gate merges.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Swift standard](swift.md)
