# 6. Runtime view

## Start, probe, and drain

1. `serve` opens the configured TCP listener and marks readiness true as it starts serving.
2. `healthcheck` requests `/healthz` and requires HTTP `200`. The readiness route answers `200` while ready and `503` otherwise.
3. On `SIGINT` or `SIGTERM`, the server marks readiness false and gives active requests up to 20 seconds to drain.

## Process a GitHub delivery

This sequence describes the adapter with a store supplied by its caller.

1. The adapter requires a secret to accept `POST /webhooks/github`. Other paths and methods get `404`. It caps the body and verifies the signature against the received bytes.
2. Intake checks the event and delivery headers. When the JSON includes a repository name, intake adds it to the event metadata. A valid `ping` returns `202` without storing an event.
3. For other valid deliveries, intake calls the store with the envelope. A successful store call returns `202`. A delivery ID conflict returns `409`, and a store outage returns `503`.

[Server lifecycle](../../../events/internal/adapters/httpserver/httpserver.go) · [Webhook adapter](../../../events/internal/adapters/httpin/httpin.go)
