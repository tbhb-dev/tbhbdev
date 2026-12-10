# Shared Go support

<!-- cspell:words testkit testscript -->

Shared Go code for factory tools that has no agent, host, run or issue concept belongs in `support`. The module uses the Go standard library and the shared Bazel Go rules, and never imports `factory/cli`, `factory/config` or `factory/x`.

The `testkit` package holds the shared `testscript` set-up, golden comparison, isolated home, no-terminal runner and command tree check. The package is for tests only: its Bazel targets are `testonly` and `depguard` rejects imports of it from non-test files.

## GitHub clients

Package `github` builds the client for the GitHub REST API. Each request reserves quota first, and a retry reserves again. One deadline bounds every call. Commands bind their own small interfaces to this client.
