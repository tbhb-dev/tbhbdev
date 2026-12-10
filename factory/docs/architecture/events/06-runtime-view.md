---
type: Architecture Overview
title: Runtime view
description: Health startup and shutdown and the standalone GitHub intake sequence.
tags: [architecture, events]
status: stable
---

# 6. Runtime view

## Start and drain the process

1. The dispatcher resolves the address. `-listen` overrides `TBHBDEV_EVENTS_LISTEN`, which defaults to `:8080` when unset or empty.
2. Once `serve` binds its socket, it starts the HTTP server and marks the process ready. `healthcheck` sends `GET /healthz` with a five-second timeout and succeeds on HTTP 200.
3. On `SIGINT` or `SIGTERM`, the process cancels the serve context. The server marks readiness false and gives in-flight requests up to twenty seconds to finish. [Health server](../../../events/internal/adapters/httpserver/httpserver.go)

## Handle a GitHub delivery

1. The standalone handler accepts `POST /webhooks/github` when configured with a signing secret. It limits the body and verifies the signature against the received bytes.
2. Intake validates the headers and payload. A valid `ping` returns HTTP 202 without a store call. For other events, the handler returns 202 after the store reports success.
3. The handler returns 401 for bad authentication, 400 for invalid input, 409 for a body conflict, 413 for a size limit, or 503 for another store failure. [Webhook adapter](../../../events/internal/adapters/httpin/httpin.go)
