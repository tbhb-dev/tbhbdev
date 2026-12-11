---
type: Standard
id: swift-ui
practice: software-development
title: Swift UI standard
description: SwiftUI architecture, state, navigation, backend calls, and accessibility for every Swift app.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift UI standard

<!-- cspell:words AppKit Bindable swiftui -->

## Purpose

Use this standard to build Swift app screens with one source for each piece of state and with navigation by value.
The screens must work for people who use VoiceOver or large text as well as for everyone else.
Stable rule IDs (`swift-ui-NNN`) let reviews and checks cite the same obligation as apps grow.

## Scope

This standard applies to the user interface code of every iOS and macOS app in a first-party tbhb-dev repository.
The factory's apps follow it, and so does any later Swift app.
The [Swift standard](swift.md) covers the language, and the [Swift security standard](swift-security.md) covers sign-in.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-ui-001` | `must` | Build each new screen in SwiftUI. | One UI framework gives every screen the same state, preview, and accessibility model, and a `UIKit` or `AppKit` representable still covers a capability that SwiftUI lacks. [SwiftUI data](https://developer.apple.com/documentation/swiftui/managing-model-data-in-your-app) | Pull request review |
| `swift-ui-002` | `must` | Make each shared model type a class with the `@Observable` macro instead of `ObservableObject` and `@Published`. | A view then updates only when a property that its `body` reads changes. [Migrating to Observable](https://developer.apple.com/documentation/swiftui/migrating-from-the-observable-object-protocol-to-the-observable-macro) | Pull request review |
| `swift-ui-003` | `must` | Declare each `@State` property `private`. | SwiftUI manages `@State` storage for the view that declares it, and a value set from outside conflicts with that storage. [State](https://developer.apple.com/documentation/swiftui/state) | SwiftLint `private_swiftui_state` under `swiftlint lint --strict`, once the config enables it (planned) |
| `swift-ui-004` | `must` | Pass a shared model to a view through its initializer or `@Environment`. | Each view states where its model comes from, and previews and tests can supply their own. [Environment](https://developer.apple.com/documentation/swiftui/environment) | Pull request review |
| `swift-ui-005` | `must` | Bind a control to a property of an `@Observable` model through `@Bindable`. | `@Bindable` gives the control a binding without copying the model into view state. [`Bindable`](https://developer.apple.com/documentation/swiftui/bindable) | Pull request review |
| `swift-ui-006` | `must` | Isolate each type that a view reads or that updates the screen to `@MainActor`. | SwiftUI reads view state on the main actor, and Swift 6 mode rejects a cross-actor read that fails its isolation check. [MainActor](https://developer.apple.com/documentation/swift/mainactor) | Swift 6 mode under `swift-001` and Pull request review |
| `swift-ui-007` | `must` | Keep `body` free of I/O and other side effects. | SwiftUI may compute `body` repeatedly, at moments the code doesn't control. [SwiftUI data](https://developer.apple.com/documentation/swiftui/managing-model-data-in-your-app) | Pull request review |
| `swift-ui-008` | `must` | Start a view's asynchronous work in its `.task` modifier. | SwiftUI cancels a `.task` when the view disappears. The work then stops with the screen. [task](https://developer.apple.com/documentation/swiftui/view/task(name:priority:file:line:_:)) | Pull request review |
| `swift-ui-009` | `must` | Call a backend only through its generated client. | Every call then goes through one typed contract. [swift-openapi-generator](https://github.com/apple/swift-openapi-generator) | Pull request review |
| `swift-ui-010` | `must` | Navigate with `NavigationStack` or `NavigationSplitView` and value-based `navigationDestination(for:destination:)`. | Apple deprecated `NavigationView`, and a destination keyed by value lets the app restore or deep-link a path. [`NavigationStack`](https://developer.apple.com/documentation/swiftui/navigationstack) · [`NavigationView`](https://developer.apple.com/documentation/swiftui/navigationview) | Pull request review |
| `swift-ui-011` | `should` | Store a stack's navigation path in a model as a `NavigationPath` or an array of route values. | Code outside the view can then push, pop, or restore a route. [`NavigationPath`](https://developer.apple.com/documentation/swiftui/navigationpath) | Pull request review |
| `swift-ui-012` | `must` | Give each control without visible text an `accessibilityLabel`. | VoiceOver reads the label, and an icon-only button without one reads as its image name or nothing. [`accessibilityLabel`](https://developer.apple.com/documentation/swiftui/view/accessibilitylabel(_:)) | Pull request review, and `performAccessibilityAudit()` in the app's UI tests (planned) |
| `swift-ui-013` | `must` | Set text sizes with text styles such as `.body` or `.headline`, not fixed point sizes. | Text styles scale with the user's Dynamic Type setting. [`DynamicTypeSize`](https://developer.apple.com/documentation/swiftui/dynamictypesize) · [Scaling fonts](https://developer.apple.com/documentation/uikit/scaling-fonts-automatically) | Pull request review, and `performAccessibilityAudit()` in the app's UI tests (planned) |
| `swift-ui-014` | `must` | Show state with text or a symbol as well as color. | A user who can't tell the colors apart still needs to read the state. [Human Interface Guidelines](https://developer.apple.com/design/human-interface-guidelines/accessibility) | Pull request review |
| `swift-ui-015` | `must` | Use semantic system colors or asset catalog colors with dark variants. | Fixed colors can lose contrast in Dark Mode or with Increase Contrast turned on. [Human Interface Guidelines](https://developer.apple.com/design/human-interface-guidelines/accessibility) | Pull request review, and `performAccessibilityAudit()` in the app's UI tests (planned) |
| `swift-ui-016` | `must` | Run `performAccessibilityAudit()` on each screen that a UI test opens. | The audit flags missing labels, clipped text, and low contrast on the running app. [performAccessibilityAudit](https://developer.apple.com/documentation/xcuiautomation/xcuiapplication/performaccessibilityaudit(for:_:)) | UI tests through `ios_ui_test` (planned) |
| `swift-ui-017` | `should` | Give each view a `#Preview` with the states that a reader needs to review it. | A reviewer can see each state without building the app and clicking through to it. [Previews in Xcode](https://developer.apple.com/documentation/swiftui/previews-in-xcode) | Pull request review |
| `swift-ui-018` | `must` | Make backend calls from a model or service type, not from a view. | Views stay testable without a network, and previews can render with stub models. [SwiftUI data](https://developer.apple.com/documentation/swiftui/managing-model-data-in-your-app) | Pull request review |

### Retired IDs (never reused)

None.

## How it's checked

In Swift 6 mode, the compiler verifies isolation to the main actor.
SwiftLint checks `private_swiftui_state` once the project's `.swiftlint.yml` enables its opt-in rules, as `swift-027` requires.
For the accessibility rules, UI tests are to call `performAccessibilityAudit()` on each screen they open, and an audit issue fails the test.
That check waits for a spike on the hosted macOS image. Until it passes, reviewers check those rules along with the rest against the changed views and models.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Swift standard](swift.md)
- [Swift testing standard](swift-testing.md)
- [Swift security standard](swift-security.md)
- [Swift performance standard](swift-performance.md)
