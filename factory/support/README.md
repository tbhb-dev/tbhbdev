# Shared Go support

<!-- cspell:words testkit testscript -->

Shared Go code for factory tools that has no agent, host, run or issue concept belongs in `support`. The module uses the Go standard library and the shared Bazel Go rules, and never imports `factory/cli`, `factory/config` or `factory/x`.

The `testkit` package holds the shared `testscript` set-up, golden comparison, isolated home, no-terminal runner and command tree check. The package is for tests only: its Bazel targets are `testonly` and `depguard` rejects imports of it from non-test files.

The `telemetry` package resolves the OTLP endpoint settings from the environment and the Claude settings files, and enforces the destination allowlist. It uses only the standard library. The command log line and span export follow in a later change.
