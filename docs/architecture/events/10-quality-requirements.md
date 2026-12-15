# 10. Quality requirements

| Quality | Scenario | Expected result |
| --- | --- | --- |
| Operability | An operator probes a running listener, then signals it to stop. | Service liveness answers `200`, service readiness drops during shutdown, and the server allows up to 20 seconds for active requests to finish. |
| Authenticity | A request has a missing or invalid signature and a body below the limit. | The adapter returns `401` and leaves the store untouched. |
| Resource use | A GitHub webhook delivery exceeds 6 MiB. | The adapter returns `413` without reading the whole body. |
| Retry safety | The store receives the same delivery key again. | A matching body succeeds. A different body returns a conflict through the adapter. |

The [command tests](../../../factory/events/internal/cli/cli_test.go) cover the live health path. The [adapter tests](../../../factory/events/internal/adapters/httpin/httpin_internal_test.go) exercise intake with a test store.
