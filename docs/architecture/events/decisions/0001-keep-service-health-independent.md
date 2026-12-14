# 1. Keep service health independent

Date: 2026-12-10

## Status

Accepted

## Context

The service needs a deployable process with a health probe while the event store and delivery path are under development.

## Decision

Run liveness and readiness on the service listener without opening connections to a broker or store. Mark the listener unready before draining it on shutdown.

## Consequences

Operators can check the binary and container independently. Readiness describes the listener. When the service connects to a store, its maintainers need to decide how a store failure affects readiness.

[HTTP server](../../../../factory/events/internal/adapters/httpserver/httpserver.go)
