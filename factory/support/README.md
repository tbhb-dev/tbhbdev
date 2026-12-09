# Shared Go support

Shared Go code for factory tools that has no agent, host, run or issue concept belongs in `support`. The module uses the Go standard library and the shared Bazel Go rules, and never imports `factory/cli`, `factory/config` or `factory/x`.
