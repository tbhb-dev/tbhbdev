---
description: Run the TLA+ model checker on a specification as a Bazel test.
status: stable
tags: [formal-methods, bazel]
title: TLA+ model checks
type: Readme
---

# TLA+ model checks

Load `tla_model_check_test` from `@tbhb_rules_tla//:defs.bzl`. One target checks one configuration of a specification.

```starlark
tla_model_check_test(
    name = "design_test",
    spec = "Loop.tla",
    modules = ["LoopTypes.tla"],
    config = "design.cfg",
)

tla_model_check_test(
    name = "seeded_weakness_test",
    spec = "Loop.tla",
    modules = ["LoopTypes.tla"],
    config = "seeded_weakness.cfg",
    expect = "invariant",
    violates = "NoLostWork",
)
```

The Temporal Logic Checker (TLC) runs from a pinned `tla2tools.jar` on the pinned Java runtime, with deadlock checking off, `-workers auto`, and its state directory under `TEST_TMPDIR`. The rule needs no system Java. Targets run on Linux and macOS, on x86_64, and on arm64.

The test passes when TLC exits as `expect` says: `"ok"` for 0, `"invariant"` for 12, `"property"` for 13. Any other exit fails the test and prints the TLC output. The macro reference at `docs/reference/tla.md` documents `violates`, the exit codes, and the pinned version.
