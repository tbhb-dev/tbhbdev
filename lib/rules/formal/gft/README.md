---
description: Check goal-function tree data with CUE schemas and a lint, as a Bazel test.
status: stable
tags: [formal-methods, bazel]
title: Goal-function tree checks
type: Readme
---

# Goal-function tree checks

Load `gft_lint_test` from `@tbhb_rules_gft//:defs.bzl`. A target checks the tree fragments of a model together with its registry and its fault tree.

```starlark
gft_lint_test(
    name = "model_test",
    tree = ["tree/intake.json", "tree/review.json"],
    state_variables = "state_variables.json",
    fault_tree = "fault_tree.json",
    expect = {
        "nodes": 40,
        "phases": 2,
        "triggers": 6,
        "fault_tree_leaves": 5,
        "state_variables": 3,
        "errors": 0,
        "implicit_dont_act": 4,
    },
)
```

CUE first checks each file against its schema. Then the lint runs its rules over all the files together, and the test passes when every count equals its `expect` value. A schema error fails the test, and so does a different count, which also prints the report. Lint errors count too: a model with a known error sets `errors` to the number it has.

Pinned `tbhb_rules_cue` provides CUE. Pinned Python from `tbhb_rules` runs the lint with no packages. Data formats, lint rules, and each count are in `docs/reference/gft.md`.
