# 6. Runtime view

## Start, probe, and drain

1. `serve` opens the configured TCP listener and marks service readiness true as it starts serving.
2. `healthcheck` requests `/healthz` and requires HTTP `200`. The service readiness route answers `200` while ready and `503` otherwise.
3. On `SIGINT` or `SIGTERM`, the server marks service readiness false and gives active requests up to 20 seconds to drain.

## Process a GitHub webhook delivery

This sequence applies when the gateway has a NATS connection configured.

1. The adapter requires a secret to accept `POST /webhooks/github`. Other paths and methods get `404`. It caps the body and verifies the signature against the received bytes.
2. Intake checks the event and webhook delivery headers and applies the configured repository filter.
3. The gateway publishes the envelope to JetStream. A successful publish returns `202`. A conflict on the webhook delivery ID returns `409`, and a JetStream outage returns `503`.
4. The archive consumer inserts the row into Postgres before acknowledging the JetStream message. When Postgres is unavailable, the message remains eligible for redelivery within the stream's retention window.

[Server lifecycle](../../../factory/events/internal/adapters/httpserver/httpserver.go) · [Webhook adapter](../../../factory/events/internal/adapters/httpin/httpin.go)
