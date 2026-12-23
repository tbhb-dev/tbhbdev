# Rules smoke workspaces

Each e2e workspace under `lib/rules/` is a Bazel root of its own. Its directory is in `.bazelignore`, so no label in the root workspace reaches its files.

A module extension, [extension.bzl](extension.bzl), finds the workspaces by path and mirrors each one's files, with those of the modules it consumes, into `@rules_smoke_workspaces`. Per workspace, [defs.bzl](defs.bzl) defines one `rules_bazel_integration_test`, `//:rules_smoke_<workspace>`.

Inside a copy of its workspace, a test runs `bazel query //...` (which fails on a broken `MODULE.bazel`) and then `bazel test //...`. Editing a rule changes the inputs of the workspaces that consume it and of no other, which lets the affected-targets step select those tests alone. Swift and Apple tests have the `macos` and `nightly-only` tags and run in the nightly rules smoke workflow.

Run them all with `bazel test //:rules_smoke`, or the Linux ones with `bazel test //:rules_smoke --test_tag_filters=-macos`. Nightly, the same targets run without cached results.
