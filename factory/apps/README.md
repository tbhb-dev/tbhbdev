# Apps

Native iOS and macOS apps for the tbhb-dev agent system, imported from the former dashboard repository. `DashboardKit` holds the code both apps share.

## Build and test

Xcode exists only on macOS, so every target here is incompatible on other systems. On a Mac, from the monorepo root, run:

```sh
bazelisk test //factory/apps/...
```

The targets use the Swift and Apple rules in `lib/rules/swift`. No target signs anything or uses a provisioning profile.
