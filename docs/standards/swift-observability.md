---
type: Standard
id: swift-observability
practice: software-development
title: Swift observability standard
description: Unified logging through the `Logger` type, privacy levels, signposts, and trace context on backend calls for every Swift app and library.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift observability standard

<!-- cspell:words NSLog OSSignposter traceparent -->

## Purpose

Use this standard to make Swift code observable on the device without leaking user data, and to join an app's backend calls to the backend's traces.
Stable rule IDs (`swift-observability-NNN`) let reviews and checks cite the same obligation.

## Scope

This standard applies to every Swift app and library in a first-party tbhb-dev repository.
The [observability standard](observability.md) sets the repository-wide signals.
This page covers what runs on an Apple device, where the unified logging system replaces a log shipper.
Rules `swift-observability-011` and `swift-observability-012` apply to code that calls a backend that records traces.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-observability-001` | `must` | Log through the `Logger` type from the `os` module. | The unified logging system stores each message cheaply and redacts private values. Console filters them by level and category. [`Logger`](https://developer.apple.com/documentation/os/logger) | Pull request review |
| `swift-observability-002` | `must` | Don't call `print`, `debugPrint`, or `NSLog` outside tests. | Their output skips the levels, categories, and privacy redaction of the unified logging system. [`Logger`](https://developer.apple.com/documentation/os/logger) | SwiftLint `custom_rules` entry under `swiftlint lint --strict` (planned) |
| `swift-observability-003` | `must` | Set each `Logger`'s subsystem to the reverse-DNS identifier of its app or library. | Console and `log` filter by subsystem, so a reader can isolate one app's messages. [Generating log messages](https://developer.apple.com/documentation/os/generating-log-messages-from-your-code) | Pull request review |
| `swift-observability-004` | `must` | Set each `Logger`'s category to the component that logs through it. | With a category per component, a reader can filter to one part of the app, such as its network code. [Generating log messages](https://developer.apple.com/documentation/os/generating-log-messages-from-your-code) | Pull request review |
| `swift-observability-005` | `must` | Declare each `Logger` as a `static let` on the type or file that uses it. | One instance per category gives every message from a component the same subsystem and category. [`Logger`](https://developer.apple.com/documentation/os/logger) | Pull request review |
| `swift-observability-006` | `must` | Give each interpolated value in a log message an explicit `privacy:` level. | The system redacts interpolated strings by default and shows numbers and Booleans in the clear. An explicit level records the author's decision either way. [`OSLogPrivacy`](https://developer.apple.com/documentation/os/oslogprivacy) | Pull request review |
| `swift-observability-007` | `must` | Don't log a token, cookie, authorization code, or key at any privacy level. | A `.private` value is still readable on a device with logging configured to show it. [`OSLogPrivacy`](https://developer.apple.com/documentation/os/oslogprivacy) | Pull request review |
| `swift-observability-008` | `must` | Log a bug in the app's own code at `.fault`. | The system keeps faults longest and records process context that helps find the bug. [`OSLogType`](https://developer.apple.com/documentation/os/oslogtype) | Pull request review |
| `swift-observability-009` | `must` | Log a failure outside the app, such as a network error, at `.error`. | Errors persist in the log store, and a reader can tell them apart from bugs at `.fault`. [`OSLogType`](https://developer.apple.com/documentation/os/oslogtype) | Pull request review |
| `swift-observability-010` | `should` | Wrap each backend call and each screen load in an `OSSignposter` interval. | Instruments then shows how long each one took on the timeline next to CPU and hang data. [`OSSignposter`](https://developer.apple.com/documentation/os/ossignposter) · [Recording performance data](https://developer.apple.com/documentation/os/recording-performance-data) | Pull request review |
| `swift-observability-011` | `must` | Send a W3C `traceparent` header on each request to a backend that records traces. | The backend's spans then join the trace that the app started, and an error report can cite one trace ID. [Trace Context](https://www.w3.org/TR/trace-context/) | Pull request review and a unit test of the client middleware |
| `swift-observability-012` | `must` | Include the request's trace ID at `.public` privacy in each log message about a failed backend call. | Someone reading the device log can find the matching backend trace. A trace ID drawn at random reveals nothing about the user. [Trace Context](https://www.w3.org/TR/trace-context/) | Pull request review |
| `swift-observability-013` | `must` | Add a third-party analytics, telemetry, or crash-reporting SDK only under a recorded Decision. | Such an SDK sends user data off the device and adds network traffic and a privacy manifest entry. [Privacy manifest files](https://developer.apple.com/documentation/bundleresources/privacy-manifest-files) | Pull request review of `MODULE.bazel` |

### Retired IDs (never reused)

None.

## How it's checked

Once the rules module adds it, each project's `.swiftlint.yml` defines a `custom_rules` entry that matches `print(`, `debugPrint(`, and `NSLog(` in non-test sources.
With `--strict`, a match fails the lint run.
The generated backend client adds `traceparent` in a client middleware, and its unit test reads the header from a stubbed request.
Reviewers check the privacy level of each interpolated value in new log calls.
For now the app sends trace context and nothing else: exporting spans from the device to the tracing backend waits for a Decision on the OpenTelemetry Swift SDK.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Observability standard](observability.md)
- [Swift standard](swift.md)
- [Swift security standard](swift-security.md)
- [Swift performance standard](swift-performance.md)
