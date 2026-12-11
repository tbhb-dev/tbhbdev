---
type: Design Appendix
title: Experimental shared packages
description: Place support code by its consumers and graduate it in one move.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Experimental shared packages

[Design overview](README.md)

<!-- cspell:words agentenv configtest fsys fsystest pkgtest processtest sshtest stdlib testkit testscript -->

## Package placement

| Home | Entry and import policy |
| --- | --- |
| `factory/cli/internal` | Keep code used only by the binary here, including Cobra, the Factory, leaf wiring, and domain policy. Go's internal rule limits outside consumers. The architecture check for the command-line tool limits each leaf to its own domain and invocation services. |
| `factory/x` | Reusable support with no API promise. Each package has a doc comment that lists its operation and consumers. Its arch component has a separate allowlist. Deny imports of the command-line tool and config. Grant individual SDK or standard-library capabilities only to their owner. |
| `factory/support` | One published module for all graduated packages, like Python's `tbhbdev.support`. Create it on first graduation. In that module, the import check rejects dependencies on the binary, config, and x modules. Allow an explicit support-to-support edge only where a package needs it. Consumers specify the exact package. |

Configuration has a separate published model and loader with [their own import rules](D-configuration.md). The vanity prefix for all four module paths is `go.tbhb.dev/tbhbdev/factory`. New shared work starts in x when the first real consumer needs the operation. Keep these packages separately classified by go-arch-lint.

| First x package | Owns | Allowed edges |
| --- | --- | --- |
| `output` | Human and JSON writers, mode selection, and the observed agent markers. | Streams and terminal libraries only as needed. May use `errs` and, if extracted, `agentenv`. Accept probed stream state and environment from the caller. |
| `errs` | Error code, message, hint, exit class, and wrapped cause. | Standard error facilities. No printing, process exit, or Cobra. |
| `process` | Context-aware runner interface and exec code. | Stdlib process and stream APIs. Domain consumers may declare a narrower interface. |
| `fsys` | Rooted filesystem access. | Stdlib filesystem APIs. Read inputs through arguments from domain code. |
| `ssh` | System ssh through the runner. | `process` only among x packages. No direct exec. |
| `agentenv` | Extract only if detection outgrows `output`. | Pure marker lookup over supplied strings and prevent imports of `output`. |

**Graduation.** A chore lists two consuming modules, links the package's passing nightly mutation score against its repository threshold, passing coverage, API docs, and examples. Move the code, docs, tests and workspace imports to `factory/support` and remove the x copy. No forwarding package. On first use wire workspace, arch policy, tags and proxy for support, publish the destination, and verify standalone pins in order. Keep old tags usable for earlier consumers. [Module checks](E-modules-and-bazel.md) · [Publication order](O-tags-and-pins.md)

## Where tests import from

Use a `pkg/pkgtest` package next to the API it fakes. Put the recording runner in `process/processtest`, rooted file fixtures in `fsys/fsystest`, SSH fixtures in `ssh/sshtest` and typed config builders in `factory/config/configtest`. Give each fake its own arch component with an edge to the package under test. A fake that needs a second fake lists that edge explicitly.

`factory/support/testkit` owns shared `testscript` setup, golden comparisons, an isolated home and a no-terminal runner. Grant `testscript` here. Keep the linked-binary harness and test wiring in `factory/cli/internal/e2e`. Only that component receives the binary data and adapter fixtures. Mark helper libraries, binaries and harness targets `testonly = True`. Allow the directory edge in go-arch-lint where tests use a helper. Enforce the production ban with `depguard` `files: ["!$test"]` and Bazel `testonly`. Prove both a rejected non-test import and a passing test import. [Boundaries](J-boundaries.md) · [Process tests](L-testing.md)
