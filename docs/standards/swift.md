---
type: Standard
id: swift
practice: software-development
title: Swift standard
description: Strict, data-race-safe, formatted Swift with typed errors, value types, narrow access, and names that follow the Swift API Design Guidelines.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift standard

<!-- cspell:words nonisolated preconcurrency swiftc swiftlint Xswiftc -->

## Purpose

Use this standard to keep Swift code strict, safe from data races, formatted, and readable at the point of use.
Stable rule IDs (`swift-NNN`) let reviews, build briefs, and checks cite the same obligation as wording evolves.

## Scope

This standard applies to every Swift package, library, app, and test target in every first-party tbhb-dev repository. Bazel builds each one.
The factory's iOS and macOS apps are examples, not the limit.
The [Swift layout standard](swift-layout.md) covers packages and build files, and the [Swift UI standard](swift-ui.md) covers SwiftUI code.
Every check lists its tool and arguments first, and a `tbhb_rules_swift` target runs it.

## Rules

<!-- vale proselint.Exclamation = NO -->

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-001` | `must` | Compile every Swift target in the Swift 6 language mode. | Swift 6 mode turns diagnostics for data races into errors and rejects global mutable state that no actor protects. [Swift 6 migration guide](https://www.swift.org/migration/documentation/migrationguide/) · [SE-0412](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0412-strict-concurrency-for-global-variables.md) | `rules_swift` feature `swift.enable_v6` in the `tbhb_rules_swift` macros (planned) |
| `swift-002` | `must` | Build every target with warnings treated as errors in CI. | A warning that can merge becomes background noise that hides the next real defect. [Swift module reference](../../lib/rules/docs/reference/swift.md) | `swiftc -warnings-as-errors` through the `strict` flag set in the `tbhb_rules_swift` macros |
| `swift-003` | `must` | Write each existential type with `any`. | Spelling out `any` shows where a value pays for runtime dispatch and boxing. [SE-0335](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0335-existential-any.md) | `rules_swift` feature `swift.upcoming.ExistentialAny` (planned), with warnings as errors |
| `swift-004` | `must` | Mark each `@unchecked Sendable`, `nonisolated(unsafe)`, and `@preconcurrency` with an inline exception that cites this rule and the reason. | Each one switches off a compiler check. A reviewer needs the safety argument on the same line. [Data race safety](https://www.swift.org/migration/documentation/swift-6-concurrency-migration-guide/dataracesafety) | Pull request review |
| `swift-005` | `must` | Declare `Sendable` conformance explicitly on each public type that crosses an isolation boundary. | The compiler infers `Sendable` for non-public types only, so a public type without the declaration can't cross from its module. [`Sendable`](https://developer.apple.com/documentation/swift/sendable) | Swift 6 mode under `swift-001` and Pull request review |
| `swift-006` | `should` | Use `Task` or `Task.detached` only for work that must keep running after its caller returns. | Child work started with `async let` or a task group gets cancellation and priority from its caller and finishes before its scope returns. [Concurrency](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/concurrency/) | Pull request review |
| `swift-007` | `must` | Check for cancellation inside each loop or retry in an `async` function that can run longer than one network call. | Swift cancellation is cooperative, so a task that never checks keeps running after its caller has moved on. [Concurrency](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/concurrency/) | Pull request review |
| `swift-008` | `must` | Report a recoverable failure by throwing an `Error`, not by returning `nil`, a sentinel value, or a Boolean. | A thrown error contains its cause, and the compiler makes each caller handle or propagate it. [Error handling](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/errorhandling/) | Pull request review |
| `swift-009` | `should` | Use typed throws only for a closed set of errors that callers in the same module or package switch over. | A public typed error freezes its error type into the API, and untyped `throws` stays the better default for most code. [SE-0413](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0413-typed-throws.md) | Pull request review |
| `swift-010` | `must` | Don't use `try!`, `as!`, or a force-unwrap `!` outside test targets. | Each one crashes the process on a value the code could have handled. [`force_cast`](https://realm.github.io/SwiftLint/force_cast.html) | SwiftLint `force_try` and `force_cast` under `swiftlint lint --strict`, and `force_unwrapping` once the config enables it (planned) |
| `swift-011` | `must` | Recover from, throw again, or log each error that a `catch` block receives. | An empty `catch` leaves the user and the logs with no trace of the failure. [Error handling](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/errorhandling/) | Pull request review |
| `swift-012` | `must` | Don't use `try?` on a call whose failure the user or the logs need to see. | `try?` turns the error into `nil` and drops its cause. [Error handling](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/errorhandling/) | Pull request review |
| `swift-013` | `must` | Limit `fatalError`, `precondition`, and `preconditionFailure` to broken invariants that no input or I/O failure can trigger. | A trap is right for a programmer error and wrong for input the app should reject or retry. [Error handling](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/errorhandling/) | Pull request review |
| `swift-014` | `should` | Use a `class` only when the type needs identity, inheritance, or reference semantics, and a `struct` or `enum` otherwise. | Value types copy on assignment, so no other owner can change a value behind the code's back. [Choosing between structures and classes](https://developer.apple.com/documentation/swift/choosing-between-structures-and-classes) | Pull request review |
| `swift-015` | `must` | Mark each class `final` unless its documentation says how to subclass it. | A subclass depends on its parent's internals, and `final` also lets the compiler call methods directly. [Optimization tips](https://github.com/swiftlang/swift/blob/main/docs/OptimizationTips.rst) | Pull request review |
| `swift-016` | `must` | Give each declaration the narrowest access level that its callers need. | A smaller public surface keeps changes local and makes the module's real API visible. [Access control](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/accesscontrol/) | Pull request review |
| `swift-017` | `should` | Mark an import `internal import` or `private import` when no public declaration of the module exposes the imported types. | A narrower import keeps a dependency out of the module's public interface and out of its clients' builds. [SE-0409](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0409-access-level-on-imports.md) | Pull request review |
| `swift-018` | `must` | Give each `public` or `open` declaration a `///` documentation comment. | The guidelines treat a declaration that's hard to document as a sign of a poor API. [API Design Guidelines](https://www.swift.org/documentation/api-design-guidelines/) | SwiftLint `missing_docs` under `swiftlint lint --strict`, once the config enables it (planned) |
| `swift-019` | `must` | Spell type and protocol names in `UpperCamelCase`. | Consistent case tells a reader at a glance whether a name is a type or a value. [API Design Guidelines](https://www.swift.org/documentation/api-design-guidelines/) | SwiftLint `type_name` under `swiftlint lint --strict` |
| `swift-020` | `must` | Spell every identifier other than a type or protocol name in `lowerCamelCase`. | Values, functions, and enum cases then read differently from types. [API Design Guidelines](https://www.swift.org/documentation/api-design-guidelines/) | SwiftLint `identifier_name` under `swiftlint lint --strict` |
| `swift-021` | `must` | Choose method names and argument labels so that each call reads as a grammatical phrase. | Readers see code at the call site far more often than at its declaration. [API Design Guidelines](https://www.swift.org/documentation/api-design-guidelines/) | Pull request review |
| `swift-022` | `must` | Use an imperative verb for a mutating method and the `-ed` or `-ing` form for its non-mutating twin. | The pair `sort()` and `sorted()` tells the caller which one changes the value in place. [API Design Guidelines](https://www.swift.org/documentation/api-design-guidelines/) | Pull request review |
| `swift-023` | `must` | Document the complexity of each computed property that isn't constant time. | Callers assume a property is cheap and may read it in a loop. [API Design Guidelines](https://www.swift.org/documentation/api-design-guidelines/) | Pull request review |
| `swift-024` | `must` | Format Swift sources with `swift-format` and the repository's `.swift-format` file. | One formatter removes style debates and keeps diffs to real changes. [swift-format](https://github.com/swiftlang/swift-format) | `swift-format lint --strict` through `tbhb_swift_format_test`, run by name today |
| `swift-025` | `must` | Pass SwiftLint with `--strict` and the repository's `.swiftlint.yml` on every Swift source. | `--strict` fails the run on warnings too, so no finding can wait for later. [SwiftLint](https://github.com/realm/SwiftLint) | `swiftlint lint --strict` through `tbhb_swiftlint_test` |
| `swift-026` | `must` | Keep SwiftLint's default `file_length`, `type_body_length`, `function_body_length`, and `cyclomatic_complexity` limits or set tighter ones. | With `--strict`, the warning thresholds become hard caps on file, type, and function size. [SwiftLint rules](https://realm.github.io/SwiftLint/rule-directory.html) | `swiftlint lint --strict` |
| `swift-027` | `must` | Enable every SwiftLint opt-in rule in `.swiftlint.yml` except those that the file lists under `disabled_rules`, each with a comment that gives the reason. | Opt-in rules hold most of SwiftLint's safety checks, such as `force_unwrapping`, and a reasoned list shows what each project chose to skip. [SwiftLint rules](https://realm.github.io/SwiftLint/rule-directory.html) | Pull request review of `.swiftlint.yml` (planned check of the opt-in list) |
| `swift-028` | `must` | Import every module whose members a file uses directly in that file. | A file that relies on a transitive import breaks when another file drops that import. [SE-0444](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0444-member-import-visibility.md) | `rules_swift` feature `swift.upcoming.MemberImportVisibility` (planned) |
| `swift-029` | `must` | Start each Swift file with the Apache-2.0 SPDX license identifier and the copyright line. | A reader who copies one file out of the repository still sees its license. [REUSE specification](https://reuse.software/spec/) | `reuse lint` through `reuse_test` |

<!-- vale proselint.Exclamation = YES -->

### Retired IDs (never reused)

None.

## How it's checked

The `tbhb_rules_swift` macros provide these checks.
Today the macros pass `-warnings-as-errors -strict-concurrency=complete` to `swiftc`, and `tbhb_swiftlint_test` runs a pinned SwiftLint with `--strict`.
In `lib/rules/swift/e2e/smoke`, one proof fails on a planted global variable and another fails on a planted force cast.
Rules marked planned need a change in the rules module first, such as the Swift 6 flags or the opt-in SwiftLint list.
Each lands with its own planted-defect proof.

Apple bundles `swift-format` with Xcode and doesn't publish a release binary.
CI runs the formatter once the rules module pins a copy that Bazel can fetch.

Reviewers check the rest.
For each rule that cites pull request review, they read the changed files against it.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Swift layout standard](swift-layout.md)
- [Swift testing standard](swift-testing.md)
- [Swift UI standard](swift-ui.md)
- [Swift security standard](swift-security.md)
- [Swift observability standard](swift-observability.md)
- [Swift performance standard](swift-performance.md)
- [Repository instructions](../../AGENTS.md)
