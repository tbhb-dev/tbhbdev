---
type: Architecture Overview
title: Quality requirements
description: The reliability and readiness scenarios of the workflows worker and the tests that check them.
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
| Reliability | The worker starts, polls, and drains on `SIGTERM`. | `TestServeRunsTheWorkerThenDrainsOnSIGTERM` |
| Reliability | Temporal answers late. The worker retries the dial. | `TestRetryAfterAFailedDial` |
| Reliability | Temporal never answers. The dial gives up and names the address. | `TestRetryGivesUp` |
| Reliability | A signal arrives during the dial retries. The run ends without an error. | `TestStopDuringDialRetriesIsClean` |
| Readiness | `/healthz` follows the poller. | `TestHealthzFollowsTheWorker` |
| Availability | With no deployment flags, the service answers `/version` without Temporal. | `TestBareServeAnswersVersionWithoutTemporal` |
| Maintainability | A package imports the vendors the check allows and no others. | `go_arch_lint_test` in the module BUILD file |
