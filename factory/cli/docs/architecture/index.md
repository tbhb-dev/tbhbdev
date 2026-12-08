# Architecture

The architecture of `tbhbdev-next`, the Go command-line tool, in numbered sections:

* [Introduction and goals](01-introduction-and-goals.md) - The users and goals of `tbhbdev-next` and its three module roots.
* [Constraints](02-constraints.md) - The Go module boundaries, Bazel checks, and rules for sharing the command-line project with Python.
* [Architecture decisions](09-architecture-decisions.md) - Why configuration validation uses Go methods at runtime and keeps the CUE schema in parity tests.
* [Glossary](12-glossary.md) - The terms command class, hook, wrapper, and result as the command dispatch fixtures use them.
