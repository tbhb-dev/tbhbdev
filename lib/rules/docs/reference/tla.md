---
description: The TLA+ model-check test macro, its exit codes, the violates check, and the pinned model checker version.
status: stable
tags: [formal-methods, bazel]
title: TLA+ macro reference
type: Reference
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    at: "2026-12-10T21:59:40Z"
---

# TLA+ macro reference

Load `tla_model_check_test` from `@tbhb_rules_tla//:defs.bzl`. It runs the Temporal Logic Checker (TLC) on one configuration of a TLA+ specification.

```starlark
tla_model_check_test(
    name = "counter_test",
    spec = "Counter.tla",
    config = "counter.cfg",
    modules = [],
    expect = "ok",
    violates = None,
    distinct_states = None,
    depth = None,
)
```

## Arguments

- `spec` is the root `.tla` file. `modules` lists the other `.tla` files it extends. TLC finds modules by filename, beside the specification. The test copies every input into one scratch directory and fails on a repeated filename.
- `config` is one `.cfg` file. A target checks one configuration. Give each configuration of a specification its own target.
- `expect` is `"ok"` (the default), `"invariant"` or `"property"`.
- `violates` names the invariant or property that the counterexample must violate. The macro refuses it with `expect = "ok"`.
- `distinct_states` and `depth` are numbers that TLC's final summary must report. The macro refuses them unless `expect = "ok"`, because a violation stops TLC before it has a complete state graph.
- Other keywords, such as `tags` and `size`, go to the test.

## What TLC runs with

TLC runs as `tlc2.TLC -deadlock -workers auto`. The `-deadlock` flag turns deadlock checking off, so a model that stops isn't an error. TLC keeps its state directory under `TEST_TMPDIR` and ignores the Java option variables of the environment.

## Exit codes

| `expect` | TLC exit | Meaning |
| --- | --- | --- |
| `"ok"` | 0 | The model holds. |
| `"invariant"` | 12 | TLC found a violation of an invariant. |
| `"property"` | 13 | TLC found a violation of a temporal property. |

Any other exit, or a different one, fails the test. The failure prints the expected and actual exit, then the full TLC output.

## The violates check

With `expect = "invariant"`, the output must also say `Invariant <name> is violated`.

TLC 1.7.4 prints `Temporal properties were violated` for a temporal property and doesn't name it. With `expect = "property"`, the test reads the config and requires `violates` to be the one name under `PROPERTY` or `PROPERTIES`. Exit 13 then comes from that property. The check drops line comments (`\*`) from the config and can't read block comments.

A seeded configuration passes on its own counterexample, and a different violated invariant or a config that lists other properties fails the test.

## The state count and depth

With `distinct_states`, the summary line `N states generated, M distinct states found` must have `M` equal to the number given. With `depth`, the line `The depth of the complete state graph search is N.` must match. A mismatch fails the test with the expected and found numbers, then the full TLC output. Use them to pin the size of a design check, so a change to a specification that shrinks or grows its state space shows up as a failure.

## Tool pins

- `pins/extensions.bzl` pins `tla2tools.jar` as an `http_file` with a Secure Hash Algorithm 256 digest, at release v1.7.4 (TLC 2.19). The jar runs on the pinned Temurin runtime that Structurizr uses, which covers Linux and macOS (x86_64 and arm64).
- v1.7.4 is the latest stable release. The v1.8.0 prerelease is a jar that its maintainers rebuild in place, so a digest pinned to it stops matching.
- To update the pin, download the release asset outside the source tree, compute its digest, and change the URL and digest together. Use `override_repo` on the `tools` extension to replace the `tbhb_rules_tla2tools` hub.
