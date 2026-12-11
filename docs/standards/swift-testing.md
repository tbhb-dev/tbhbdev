---
type: Standard
id: swift-testing
practice: software-development
title: Swift testing standard
description: What Swift tests use and show, from library unit tests through UI tests, sanitizers, coverage, and snapshots.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift testing standard

<!-- cspell:words XCUI XCTMetric -->

## Purpose

Specify which framework each kind of Swift test uses and what it must show.
Make failures reproducible by controlling time, the network, and the simulator.

## Scope

Apply these rules to new and changed tests in every Swift project in a first-party tbhb-dev repository.
Rule IDs use the prefix `swift-testing`.
Each check works through the `tbhb_rules_swift` macros.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-testing-001` | `must` | Write new unit and integration tests with Swift Testing (`import Testing`, `@Test`, `#expect`). | Swift Testing reports each expression's values on failure and runs tests in parallel by default. [Swift Testing](https://developer.apple.com/documentation/testing) | Pull request review |
| `swift-testing-002` | `must` | Write UI tests and performance tests with `XCTest`. | Swift Testing has no UI automation or performance metric API, and `XCUIApplication` and `XCTMetric` belong to `XCTest`. [`XCUIAutomation`](https://developer.apple.com/documentation/xcuiautomation) · [Performance tests](https://developer.apple.com/documentation/xcode/writing-and-running-performance-tests) | Pull request review |
| `swift-testing-003` | `must` | Use the assertions of one framework in each test function. | The frameworks interoperate, but one framework per test keeps every failure report in one format and shows which runner executes the test. | Pull request review |
| `swift-testing-004` | `must` | Use `#require` for a precondition whose failure makes the rest of the test meaningless. | `#require` stops the test at the first broken precondition instead of reporting follow-on failures that only repeat the first. [Expectations](https://developer.apple.com/documentation/testing/expectations) | Pull request review |
| `swift-testing-005` | `should` | Pass cases to `@Test(arguments:)` instead of looping over them inside one test. | Each argument runs and reports as its own test case. [Parameterized testing](https://developer.apple.com/documentation/testing/parameterizedtesting) | Pull request review |
| `swift-testing-006` | `must` | Test library logic in a test target with no app host. | A hosted test boots an app, and on iOS a simulator, though library code runs without either. [Swift module reference](../../lib/rules/docs/reference/swift.md) | Pull request review |
| `swift-testing-007` | `must` | Run iOS tests in CI on a simulator. | CI runners have simulators and no devices, and the existing iOS test fails unless `targetEnvironment(simulator)` holds. [Swift module reference](../../lib/rules/docs/reference/swift.md) | `tbhb_ios_unit_test` |
| `swift-testing-008` | `must` | Run each library's unit tests under AddressSanitizer. | AddressSanitizer catches use-after-free and buffer overflows that pass a plain run. [Diagnosing issues early](https://developer.apple.com/documentation/xcode/diagnosing-memory-thread-and-crash-issues-early) | `tbhb_swift_sanitizer_test` with `asan` |
| `swift-testing-009` | `must` | Run each library's unit tests under ThreadSanitizer, in a run separate from AddressSanitizer. | ThreadSanitizer catches data races that pass a plain run, and it can't share a process with AddressSanitizer. [Diagnosing issues early](https://developer.apple.com/documentation/xcode/diagnosing-memory-thread-and-crash-issues-early) | `tbhb_swift_sanitizer_test` with `tsan` |
| `swift-testing-010` | `must` | Reach 100% line, function, and region coverage in each library module, with no exclusions. | A test then runs each reachable region. Swift doesn't emit branch regions yet, so region coverage stands in. [llvm-cov](https://llvm.org/docs/CommandGuide/llvm-cov.html) | Pull request review until the Bazel coverage report of a `swift_test` has data (planned `llvm-cov` check) |
| `swift-testing-011` | `must` | Replace the network, the clock, and random sources in unit tests with values the test controls. | A test that calls a real server or reads the real clock can pass or fail for reasons outside the code. [`URLProtocol`](https://developer.apple.com/documentation/foundation/urlprotocol) | Pull request review |
| `swift-testing-012` | `must` | Await an asynchronous result or use `confirmation` instead of sleeping for a fixed time. | A fixed sleep is slow on a fast machine and flaky on a busy one. [Testing asynchronous code](https://developer.apple.com/documentation/testing/testing-asynchronous-code) | Pull request review |
| `swift-testing-013` | `should` | Give each test that awaits I/O a `.timeLimit` trait. | A hung test then fails with its name instead of stalling the whole run. [`TimeLimitTrait`](https://developer.apple.com/documentation/testing/timelimittrait) | Pull request review |
| `swift-testing-014` | `must` | Find UI test elements by `accessibilityIdentifier`, not by visible text. | Copy changes and translations then leave the test intact. [`accessibilityIdentifier`](https://developer.apple.com/documentation/swiftui/view/accessibilityidentifier(_:)) | Pull request review |
| `swift-testing-015` | `must` | Cover each approval and each destructive action in an iOS app with a UI test of the built app against a stubbed backend. | These flows cross the app and the backend contract, and a unit test can't exercise the screens a user taps through. [`XCUIAutomation`](https://developer.apple.com/documentation/xcuiautomation) | UI test through `ios_ui_test` (planned) |
| `swift-testing-016` | `must` | Record reference images for snapshots only with the pinned Xcode and simulator runtime. | Rendering differs between Xcode and runtime versions, so a reference from another setup fails for reasons outside the code. [SnapshotTesting](https://github.com/pointfreeco/swift-snapshot-testing) | Pull request review |
| `swift-testing-017` | `must` | Run snapshot tests with recording off, so a missing reference image fails the test. | A test that records its own missing reference passes without comparing anything. [SnapshotTesting](https://github.com/pointfreeco/swift-snapshot-testing) | Pull request review |
| `swift-testing-018` | `must` | Give each new Swift gate a planted defect and a test that expects the gate to fail on it. | A gate without a failing case may never have run. The rules module proves its SwiftLint, strict flag, and sanitizer checks this way. [Swift module reference](../../lib/rules/docs/reference/swift.md) | `expect_failure_test` |

### Retired IDs (never reused)

None.

## How it's checked

A failing `@Test` fails a `tbhb_swift_test`, a hosted `tbhb_macos_unit_test`, and a hosted `tbhb_ios_unit_test` under `rules_swift` 4.2.2 and `rules_apple` 5.4.0.
The first adopter of Swift Testing adds the planted-failure proof that `swift-testing-018` requires.

Coverage under Bazel is pending: when the rules module measured it, the Bazel report for a `swift_test` contained zero line records.
Until the rules module has a coverage tool, reviewers read the `llvm-cov` output that a local `swift test --enable-code-coverage` run prints.
Snapshot and UI tests wait for their spikes, which check that references load from Bazel's `runfiles` tree and that `ios_ui_test` boots a simulator reliably on the hosted image.
Reviewers check the remaining rules against the changed tests.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Swift standard](swift.md)
- [Swift layout standard](swift-layout.md)
- [Swift UI standard](swift-ui.md)
- [Swift performance standard](swift-performance.md)
