---
description: How to scan Bazel sources and test ast-grep rules.
status: stable
tags: [bazel, lint]
title: Ast-grep lint and rule tests
type: Reference
---

# Ast-grep lint and rule tests

Declare the files to scan in `srcs`. In `rule_dirs`, pass one `filegroup` per rule set with the `sgconfig.yml` and all rules and utilities it references. Bazel runs the pinned ast-grep binary against repository-relative paths. A finding at any severity fails the scan.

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

Put each rule set in its own directory. To share a set with other packages, export a public `filegroup` that consumers can pass in `rule_dirs`. The example rule flags calls to `ast_grep_example_placeholder()`.

Add both valid and invalid cases. Store their YAML files in the directory named in `testConfigs` and include them in the same `filegroup` as the rules. Run `bazel test //:ast_rule_test` to check which cases match. The test skips snapshots.

## No-I/O rules for unit tests

The `//lint/ast_grep:no_io_rules` filegroup holds five rules that flag I/O in files under `tests/unit`: `no-io-subprocess`, `no-io-socket`, `no-io-filesystem`, `no-io-git` and `no-io-sleep`. They cover process starts, socket use and host lookups, real filesystem calls and the `tmp_path` fixtures, git invocations and libraries, and sleeps. Files outside `tests/unit` never match.

Existing unit tests still use I/O, so run the scan on new and changed files only:

```shell
bazel run //factory/cli:ast_grep_no_io -- --changed origin/main
```

Fake the boundary instead of silencing a finding. `bazel test //lint/ast_grep:no_io_rule_test` checks the cases and `//lint/ast_grep:no_io_planted_test` checks that a planted unit test fails the changed-only scan.
