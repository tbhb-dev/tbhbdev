---
type: Standard
id: swift-layout
practice: software-development
title: Swift layout standard
description: Package, module, and build-file layout of every Swift project, with Bazel as its one build.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift layout standard

<!-- cspell:words xcodeproj xcworkspace infoplists plutil -->

## Purpose

Use this standard to give every Swift project the same package and module layout and one source of truth for its build.
Stable rule IDs (`swift-layout-NNN`) let reviews, build briefs, and checks cite the same layout obligation as projects grow.

## Scope

This standard applies to every Swift package, library, and app in every first-party tbhb-dev repository.
Every first-party tbhb-dev repository builds Swift code with the `tbhb_rules_swift` macros. A `Package.swift` isn't part of any rule here.
The [Swift standard](swift.md) sets compiler and lint rules, and the [dependencies standard](dependencies.md) sets how to add and update a dependency.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-layout-001` | `must` | Build Swift code with the `tbhb_rules_swift` macros. | One build in every repository gives CI and local runs the same graph, flags, and checks. [`rules_swift`](https://github.com/bazelbuild/rules_swift) · [`rules_apple`](https://github.com/bazelbuild/rules_apple) | Pull request review |
| `swift-layout-002` | `must` | Don't commit an `.xcodeproj` or `.xcworkspace` directory. | Xcode writes project files as large XML that merges badly and drifts from the real build. `rules_xcodeproj` generates a project from the Bazel targets for local editing. [`rules_xcodeproj`](https://github.com/MobileNativeFoundation/rules_xcodeproj) | Pull request review |
| `swift-layout-003` | `must` | Put each library module's sources in `Sources/<Module>/` and its tests under `Tests/`, in `Tests/<Module>/` or `Tests/<Module>Tests/`. | A fixed layout lets readers find the sources and tests of any Bazel target. [Swift Package Manager](https://github.com/swiftlang/swift-package-manager) | Pull request review |
| `swift-layout-004` | `must` | Put each app's entry point in `<Platform>/` and its hosted tests in `<Platform>/Tests/`, where `<Platform>` is `iOS` or `macOS`. | A fixed place for each platform's entry point and its tests lets readers find both in any repository. [Swift module reference](../../lib/rules/docs/reference/swift.md) | Pull request review |
| `swift-layout-005` | `must` | Limit an app target to its `@main` type with its scenes and the code that wires library modules together. | Logic in a library runs in a plain `swift test` or `swift_test` without a simulator or app host. [Swift module reference](../../lib/rules/docs/reference/swift.md) | Pull request review |
| `swift-layout-006` | `must` | Share code between an iOS app and a macOS app through a library module that both depend on. | Compiling one file into two targets hides the dependency and doubles the build. [Swift module reference](../../lib/rules/docs/reference/swift.md) | Pull request review |
| `swift-layout-007` | `must` | Give each module the `UpperCamelCase` name of its directory under `Sources/`. | A module name is a type-like namespace in `import` statements, and a matching directory makes it easy to find. [API Design Guidelines](https://www.swift.org/documentation/api-design-guidelines/) | Pull request review |
| `swift-layout-008` | `must` | Pin each third-party Swift dependency in `MODULE.bazel` and commit `MODULE.bazel.lock`. | The lock records the exact revision of every dependency. Each build then fetches the same code. [Bazel modules](https://bazel.build/external/module) | Pull request review |
| `swift-layout-009` | `must` | Pin one Xcode version for every Swift build, with `--xcode_version` in `.bazelrc`. | Bazel can't fetch Xcode, so a named version is the only guard against a different toolchain on the runner. [Swift module reference](../../lib/rules/docs/reference/swift.md) | Pull request review |
| `swift-layout-010` | `must` | Set each app's deployment target to iOS 17.0 or later and macOS 14.0 or later. | The Observation framework that the [Swift UI standard](swift-ui.md) requires starts at those versions. [Observation](https://developer.apple.com/documentation/observation) | Pull request review of `minimum_os_version` or `platforms:` |
| `swift-layout-011` | `must` | Check in generated Swift client code. | A reader can review generated diffs, and the build doesn't run a generator. [swift-openapi-generator](https://github.com/apple/swift-openapi-generator) | Pull request review |
| `swift-layout-012` | `must` | Pair each checked-in generated Swift file with a test that regenerates it and fails on any difference. | A stale generated client compiles but disagrees with the contract it claims to follow. [swift-openapi-generator](https://github.com/apple/swift-openapi-generator) | Bazel `diff_test` |
| `swift-layout-014` | `must` | Mark every Apple-only Bazel target with `target_compatible_with` for the Apple platforms in a repository whose CI also builds on Linux. | Linux CI then skips the target instead of failing to resolve an Xcode toolchain. [Swift module reference](../../lib/rules/docs/reference/swift.md) | `bazel test //...` on a Linux runner |
| `swift-layout-015` | `must` | Put `README.md` and `OWNERS` at the root of each Swift project directory. | Readers can find what the code does and who owns it. [Go layout standard](go-layout.md) | Pull request review |
| `swift-layout-016` | `must` | Turn on the `rules_swift` features `swift.layering_check_swift` and `swift.layering_check_unused_deps` for every first-party Swift target. | The build then fails on an import that the target doesn't declare and on a declared dependency that nothing imports. [`rules_swift`](https://github.com/bazelbuild/rules_swift) | `tbhb_rules_swift` macros (planned) |
| `swift-layout-017` | `must` | Lint each property list file with `plutil -lint`. | A malformed `Info.plist` or entitlements file can build and then fail at install or launch. | `plutil -lint` in a Bazel test (planned) |

### Retired IDs (never reused)

`swift-layout-013`, which asked for a `Package.swift` beside the Bazel target of a library that consumers outside Bazel import. Every repository builds with Bazel, so no such consumer exists.

## How it's checked

In `factory/apps`, the Bazel macros wrap each app's sources in a `<name>_lib` library and mark every target Apple-only.
Wildcard builds skip those targets on Linux.
CI on the pinned macOS image runs them by name.
Reviewers check the layout rules against the changed files.

## Exceptions

| Rule | Scope | Reason |
| --- | --- | --- |
| `swift-layout-014` | Test consumers under `lib/rules/**/e2e/` | Each is its own Bazel module, and the Swift module's `.bazelignore` keeps it out of wildcard builds of that module. |
| `swift-layout-015` | Test consumers under `lib/rules/**/e2e/` | Each is a fixture of the rules module that owns it, and that module's `OWNERS` covers it. |

## Related

- [Standard for writing standards](standards.md)
- [Swift standard](swift.md)
- [Swift testing standard](swift-testing.md)
- [Dependencies standard](dependencies.md)
- [Bazel standard](bazel.md)
