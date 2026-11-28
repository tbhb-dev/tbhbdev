---
description: How to scan Bazel sources and test ast-grep rules.
status: stable
tags: [bazel, lint]
title: ast-grep lint
type: Reference
---

# ast-grep lint

Load `ast_grep_lint` from `@tbhb_rules//lint:defs.bzl`. Pass a `filegroup` for each rule directory. Each group includes one `sgconfig.yml` and the rules and utilities it references within that directory. The target uses the pinned ast-grep binary, preserves repository-relative source paths, and fails on matches from enabled rules at any severity.

```starlark
load("@tbhb_rules//lint:defs.bzl", "ast_grep_lint", "ast_grep_test")

ast_grep_lint(
    name = "ast_lint",
    srcs = glob(["tests/**/*.py"]),
    rule_dirs = ["//quality:ast_grep_rules"],
)

ast_grep_test(
    name = "ast_rule_test",
    rule_dir = "//quality:ast_grep_rules",
)
```

`bazel run //:ast_lint` scans all declared sources. `bazel run //:ast_lint -- --changed origin/main` scans declared sources whose tracked paths differ from the merge base of `origin/main` and `HEAD`. The base ref must exist locally. The scan includes staged and unstaged changes to tracked files and passes if it selects no sources.

## Rule directories

Keep each rule set in its own directory with an `sgconfig.yml` and its rule YAML files. Export a public `filegroup` for a shared rule set so other packages can use it in `rule_dirs`. The example rule flags calls to `ast_grep_example_placeholder()` and exercises the lint target with passing and failing source files.

Add valid and invalid cases in YAML files under the directory named in the config's `testConfigs`. Include those files in the same `filegroup`. `bazel test //:ast_rule_test` checks whether the valid cases pass and the invalid cases match the rule, using ast-grep's test command with snapshots disabled.
