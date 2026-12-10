---
type: Architecture Overview
title: Quality requirements
description: The reliability and security scenarios of the workflows worker and the tests that check them.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 10. Quality requirements

| Quality | Scenario | Check |
| --- | --- | --- |
| Reliability | The worker can't reach Temporal. It exits with an error that names the address. | `TestRunDialFailureNamesAddress` |
| Reliability | A client starts `ping`. It returns its input through `echo`. | `TestPingWorkflowEndToEnd` |
| Security | A TLS flag is set. The worker verifies the server with TLS 1.2 or later. | `TestSetTLSBuildsMutualConfig` |
| Security | A certificate has no key, or a CA file has no certificate. The worker refuses to start. | `TestSetTLSRejectsHalfPair`, `TestSetTLSRejectsBadCA` |
| Usability | A bad flag prints the usage line with every TLS flag. | `TestRunUsageErrors`, `TestUsageListsTLSFlags` |
| Maintainability | A package imports only the vendors the check allows. | `go_arch_lint_test` in [BUILD.bazel](../../../workflow-worker/BUILD.bazel) |
