# Apps

Native iOS and macOS apps for the tbhb-dev agent system, imported from the former dashboard repository. `DashboardKit` holds the code both apps share.

## Build and test

Xcode runs on macOS alone, so every target here is incompatible on other systems. The `manual` tag on each target makes a wildcard such as `//...` skip it. On a Mac, from the monorepo root, run:

```sh
bazelisk test //factory/apps:all
```

The targets use the Swift and Apple rules in `lib/rules/swift`. No target signs anything or uses a provisioning profile.
