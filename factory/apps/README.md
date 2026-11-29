# Apps

Native iOS and macOS apps for the tbhb-dev agent system, imported from the former dashboard repository. `DashboardKit` holds the code both apps share.

## Build and test

Xcode runs on macOS. Wildcards skip targets tagged `manual`, including both app tests. On a Mac, run each test target explicitly from the monorepo root.

```sh
bazelisk test //factory/apps:ios_app_test //factory/apps:macos_app_test //factory/apps:swiftlint_test
```

The targets use the Swift and Apple rules in `lib/rules/swift`. No target signs anything or uses a provisioning profile.
