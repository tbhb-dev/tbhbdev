---
type: Standard
id: swift-performance
practice: software-development
title: Swift performance standard
description: Main-actor responsiveness, measured launch and hot paths, list identity, and memory cycles for every Swift app.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift performance standard

<!-- cspell:words LazyVStack -->

## Purpose

Use this standard to keep Swift apps responsive and to back each performance claim with a measurement.
Stable rule IDs (`swift-performance-NNN`) let reviews and checks cite the same obligation.

## Scope

This standard applies to every Swift app and library in a first-party tbhb-dev repository.
The [efficiency standard](efficiency.md) sets the repository-wide rules, and this page adds what's specific to Apple platforms.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-performance-001` | `must` | Don't run file, network, or database I/O synchronously on the main actor. | Apple's guidance treats main-thread work over 100 ms after a tap as a hang the user notices. [Improving app responsiveness](https://developer.apple.com/documentation/xcode/improving-app-responsiveness) | Pull request review |
| `swift-performance-002` | `must` | Attach an Instruments trace or a test measurement to each pull request that claims a speed or memory change. | A claim without a measurement can't show whether the change helped, did nothing, or made things worse. [Improving your app's performance](https://developer.apple.com/documentation/xcode/improving-your-app-s-performance) | Pull request review |
| `swift-performance-003` | `should` | Measure each app's launch with `XCTApplicationLaunchMetric` in a UI performance test. | A launch measurement shows whether a change made startup slower before users notice. [`XCTApplicationLaunchMetric`](https://developer.apple.com/documentation/xctest/xctapplicationlaunchmetric) · [Reducing launch time](https://developer.apple.com/documentation/xcode/reducing-your-app-s-launch-time) | Pull request review |
| `swift-performance-004` | `must` | Render a collection with no fixed small bound in a `List`, `LazyVStack`, or `LazyVGrid`. | Lazy containers build only the rows on screen, while a `VStack` builds every row up front. [Creating performant scrollable stacks](https://developer.apple.com/documentation/swiftui/creating-performant-scrollable-stacks) | Pull request review |
| `swift-performance-005` | `must` | Give each `ForEach` element a stable identity taken from the data, never its index or a value that the view creates while rendering. | SwiftUI matches rows across updates by identity, and an unstable identity rebuilds rows and drops their state. [`ForEach`](https://developer.apple.com/documentation/swiftui/foreach) | Pull request review |
| `swift-performance-006` | `must` | Capture `self` weakly in each escaping closure that `self` stores in a property, either directly or by way of another object that it references. | A strong capture there forms a reference cycle that keeps both objects in memory for the life of the process. [Automatic reference counting](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/automaticreferencecounting/) | Pull request review and the Leaks instrument |
| `swift-performance-007` | `should` | Use a generic parameter instead of an `any` existential in a loop that runs per element or per frame. | The compiler can specialize a generic and call it directly, while an existential needs a box and a table lookup on each call. [Optimization tips](https://github.com/swiftlang/swift/blob/main/docs/OptimizationTips.rst) | Pull request review |
| `swift-performance-008` | `must` | Build release artifacts with optimization and whole-module optimization on. | Whole-module optimization lets the compiler inline and specialize across files in a module. [Optimization tips](https://github.com/swiftlang/swift/blob/main/docs/OptimizationTips.rst) | `bazel build -c opt` with the `rules_swift` feature `swift.opt_uses_wmo` in a release job (planned) |
| `swift-performance-009` | `should` | Fetch a backend list a page at a time when it can grow without a fixed bound. | A small page decodes and renders within one frame budget, whatever the list's total size. | Pull request review of the client and its contract |

### Retired IDs (never reused)

None.

## How it's checked

The first Swift release job builds with `-c opt` and `swift.opt_uses_wmo`.
Xcode sets a baseline for a performance test from its test editor and keeps it with the Xcode project, which `swift-layout-002` keeps out of the repository.
Measurements go into the pull request instead of a checked-in baseline.
No Swift app has a performance test yet.
Reviewers check the remaining rules against the changed code.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Efficiency standard](efficiency.md)
- [Swift standard](swift.md)
- [Swift UI standard](swift-ui.md)
- [Swift observability standard](swift-observability.md)
