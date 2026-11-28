---
description: The TLA+ model-check test macro, TLC exit codes, the violates check, and the pinned TLC version.
status: stable
tags: [formal-methods, bazel]
title: TLA+ macro reference
type: Reference
---

# TLA+ macro reference

Load `tla_model_check_test` from `@tbhb_rules_tla//:defs.bzl`.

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

- `spec` is the root `.tla` file. `modules` lists the other `.tla` files it extends. TLC finds them by file name, so the test copies all of them into one scratch directory and two inputs can't share a name.
- `config` is one `.cfg` file. A target checks one configuration, so a specification with several configurations has several targets.
- `expect` is `"ok"` (the default), `"invariant"` or `"property"`.
- `violates` names the invariant or property that the counterexample must violate. The macro refuses it with `expect = "ok"`.
- Other keywords, such as `tags` and `size`, go to the test.

## What TLC runs with

TLC runs as `tlc2.TLC -deadlock -workers auto`. `-deadlock` turns deadlock checking off, so a model that stops is not an error. TLC keeps its state directory under `TEST_TMPDIR`, and it ignores the Java option variables of the environment.

## Exit codes

| `expect` | TLC exit | Meaning |
| --- | --- | --- |
| `"ok"` | 0 | The model holds. |
| `"invariant"` | 12 | An invariant is violated. |
| `"property"` | 13 | A temporal property is violated. |

Any other exit, or a different one, fails the test. The test prints the expected and actual exit, then the whole TLC output.

## The violates check

With `expect = "invariant"`, the output must also say `Invariant <name> is violated`.

TLC 1.7.4 doesn't name a violated temporal property: it prints only `Temporal properties were violated`. With `expect = "property"`, the test therefore reads the config and requires `violates` to be the only name under `PROPERTY` or `PROPERTIES`. TLC's exit 13 then can only come from that property. The test reads line comments (`\*`) in the config, not block comments.

A seeded configuration passes only on its own counterexample. A model that violates a different invariant, or a config that lists other properties, fails.

## Tool pins

- `pins/extensions.bzl` pins `tla2tools.jar` as an `http_file` with a SHA-256 digest, at release v1.7.4 (TLC 2.19). The jar runs on the pinned Temurin runtime that Structurizr uses, so the platforms are the runtime's: Linux and macOS on x86_64 and arm64.
- v1.7.4 is the latest stable release. v1.8.0 is a prerelease whose jar is rebuilt in place, so a digest pinned to it stops matching.
- To update the pin, download the release asset outside the source tree, compute its digest, and change the URL and digest together. Use `override_repo` on the `tools` extension to replace the `tbhb_rules_tla2tools` hub.
- TLA+ tools use the MIT license.
