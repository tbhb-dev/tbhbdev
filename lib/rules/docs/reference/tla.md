---
description: The TLA+ model-check test macro, its exit codes, the violates check, and the pinned model checker version.
status: stable
tags: [formal-methods, bazel]
title: TLA+ macro reference
type: Reference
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
)
```

## Arguments

- `spec` is the root `.tla` file. `modules` lists the other `.tla` files it extends. TLC finds modules by filename, beside the specification, so the test copies every input into one scratch directory. Two inputs can't share a filename.
- `config` is one `.cfg` file. A target checks one configuration, so a specification with many configurations has many targets.
- `expect` is `"ok"` (the default), `"invariant"` or `"property"`.
- `violates` names the invariant or property that the counterexample must violate. The macro refuses it with `expect = "ok"`.
- Other keywords, such as `tags` and `size`, go to the test.

## What TLC runs with

TLC runs as `tlc2.TLC -deadlock -workers auto`. The `-deadlock` flag turns deadlock checking off, so a model that stops is not an error. TLC keeps its state directory under `TEST_TMPDIR` and ignores the Java option variables of the environment.

## Exit codes

| `expect` | TLC exit | Meaning |
| --- | --- | --- |
| `"ok"` | 0 | The model holds. |
| `"invariant"` | 12 | An invariant is violated. |
| `"property"` | 13 | A temporal property is violated. |

Any other exit, or a different one, fails the test. The failure prints the expected and actual exit, then the full TLC output.

## The violates check

With `expect = "invariant"`, the output must also say `Invariant <name> is violated`.

TLC 1.7.4 prints `Temporal properties were violated` for a temporal property and gives no name. With `expect = "property"`, the test reads the config and requires `violates` to be the sole name under `PROPERTY` or `PROPERTIES`, so exit 13 can come from that property alone. The test skips line comments (`\*`) in the config and has no support for block comments.

A seeded configuration passes on its own counterexample and on no other. A model that violates a different invariant fails, and so does a config that lists other properties.

## Tool pins

- `pins/extensions.bzl` pins `tla2tools.jar` as an `http_file` with a Secure Hash Algorithm 256 digest, at release v1.7.4 (TLC 2.19). The jar runs on the pinned Temurin runtime that Structurizr uses, so the platforms match the runtime: Linux and macOS, on x86_64 and on arm64.
- v1.7.4 is the latest stable release. The v1.8.0 prerelease is a jar that its maintainers rebuild in place, so a digest pinned to it stops matching.
- To update the pin, download the release asset outside the source tree, compute its digest, and change the URL and digest together. Use `override_repo` on the `tools` extension to replace the `tbhb_rules_tla2tools` hub.
