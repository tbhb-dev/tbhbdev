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
| Reliability | Temporal is unreachable. The worker exits with an error that includes the address. | `TestRunDialFailureNamesAddress` |
| Reliability | A client starts `ping`. It returns its input through `echo`. | `TestPingWorkflowEndToEnd` |
| Security | You set a Transport Layer Security (TLS) flag. The worker verifies the server with TLS 1.2 or later. | `TestSetTLSBuildsMutualConfig` |
| Security | A certificate has no key, or a CA file has no certificate. The worker refuses to start. | `TestSetTLSRejectsHalfPair`, `TestSetTLSRejectsBadCA` |
| Usability | A bad flag prints the usage line with every TLS flag. | `TestRunUsageErrors`, `TestUsageListsTLSFlags` |
| Maintainability | A package imports the vendors the check allows and no others. | `go_arch_lint_test` in the module BUILD file |
