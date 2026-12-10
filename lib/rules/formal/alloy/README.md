---
description: Run each check and run command of an Alloy model as a Bazel test.
status: stable
tags: [formal-methods, bazel]
title: Alloy model checks
type: Readme
---

# Alloy model checks

<!-- cspell:words UNSAT -->

Load `alloy_check_test` from `@tbhb_rules_alloy//:defs.bzl`. One target runs every `check` and `run` command of a model against the result you declare for it.

```starlark
alloy_check_test(
    name = "loop_test",
    model = "Loop.als",
    expect = {
        "NoLostWork": "UNSAT",
        "SeededWeakness": "SAT",
        "SomeRunCompletes": "SAT",
    },
)
```

Alloy 6.2.0 runs from the pinned distribution jar on the pinned Java runtime. Targets run on Linux and macOS (x86_64 and arm64).

`SAT` means Alloy found something: a counterexample for a `check`, an instance for a `run`. `UNSAT` means it found nothing within the scope. The test fails when a command reports another result, so a check expected `UNSAT` fails as soon as Alloy finds an instance. It also fails when `expect` names a command the model doesn't have, and when the model has a command `expect` leaves out. Name every `run` you declare, because Alloy calls an unnamed one `run$N`.

Optional `modules` lists the other `.als` files the model opens. Alloy finds them by filename, beside the model.
