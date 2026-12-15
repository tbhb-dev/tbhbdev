# Architecture

The architecture of `tbhbdev-next`, the Go command-line tool, in numbered sections:

* [Introduction and goals](01-introduction-and-goals.md) - The users and goals of `tbhbdev-next` and its three module roots.
* [Constraints](02-constraints.md) - The Go module boundaries, Bazel checks, and rules for sharing the command-line project with Python.
* [Context and scope](03-context-and-scope.md) - The agents, operators, and GitHub around `tbhbdev-next`, and one authenticated request to the GitHub API traced through the repository reader.
* [Solution strategy](04-solution-strategy.md) - How the Python-to-Go port moves through class dispatch, Go domain logic, and the repository reader, with each boundary's caller contract.
* [Building block view](05-building-block-view.md) - The command, domain, adapter, config, and shared packages of `tbhbdev-next` and the import edges the architecture check allows between them.
* [Runtime view](06-runtime-view.md) - How tbhbdev-next traces request, dispatch, response, and exit through root version output and the fixture hook.
* [Cross-cutting concepts](08-crosscutting-concepts.md) - How the Go configuration loader resolves the GitHub timeout and records its origin.
* [Architecture decisions](09-architecture-decisions.md) - Why configuration validation uses Go methods at runtime and keeps the CUE schema in parity tests.
* [Quality requirements](10-quality-requirements.md) - The startup and reliability scenarios of tbhbdev-next, each paired with the budget or test that checks it and the nightly job that tracks it.
* [Risks and technical debt](11-risks-and-technical-debt.md) - The temporary Python quota bridge, how it fails, how the Go repository reader refuses, and when the bridge retires.
* [Glossary](12-glossary.md) - The terms invocation class, fixture hook, test wrapper, and command result as the command dispatch fixtures use them.
