---
type: Standard
id: go-service
practice: software-development
title: Go service standard
description: Lifecycle, readiness, shutdown, HTTP boundary, and settings rules for long-running Go services.
status: active
owner: tools
updated: "2026-12-08"
---

# Go service standard

<!-- cspell:words healthz readyz -->

## Purpose

Use this standard to make long-running Go services start, report health, stop, and read settings the same way.
Stable rule IDs (`go-service-NNN`) let reviews and build briefs cite the same obligation as wording evolves.

## Scope

This standard applies to every Go binary in this repository that serves requests or runs background work until stopped, such as `factory/event-gateway` and `factory/github-metrics`. It doesn't apply to short-lived command-line tools.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `go-service-001` | `must` | Build the service's root context in `main` with `signal.NotifyContext` for `os.Interrupt` and `SIGTERM`, and pass it to every long-running goroutine. | One cancellation signal stops every part of the service together. | Pull request review |
| `go-service-002` | `must` | Serve liveness at `GET /healthz` and answer 200 while the process can handle a request, without checking any dependency. | A slow dependency doesn't make the orchestrator restart a healthy process. | Pull request review |
| `go-service-003` | `must` | Serve readiness at `GET /readyz` as a route separate from liveness, and answer 503 until every dependency the service needs to handle traffic is open and again once shutdown starts. | The orchestrator stops sending traffic to an instance that can't serve it without restarting that instance. | Pull request review |
| `go-service-004` | `must` | Exit 0 when a signal stops the service and the shutdown completes, and exit non-zero only for a startup, serve, or shutdown failure. | An orchestrator reads a clean stop as success and doesn't report a rollout as a crash. | Pull request review |
| `go-service-005` | `must` | On cancellation, fail readiness, call `http.Server.Shutdown` with a bounded timeout, wait for workers to return, then close stores and flush telemetry in that order. | In-flight requests finish and nothing writes to a closed store. | Pull request review |
| `go-service-006` | `must` | Build each `http.Server` with `ReadHeaderTimeout`, `ReadTimeout`, `WriteTimeout`, and `IdleTimeout` set, and don't use `http.ListenAndServe` or `http.DefaultServeMux`. | A slow or hostile client can't hold a connection or a handler open without bound. | Pull request review |
| `go-service-007` | `must` | Match each route on both method and exact path, answer an unknown route with 404 and a known route with another method with 405, and cap the request body size. | A service exposes only the routes it declares and can't be made to buffer an unbounded body. | Pull request review |
| `go-service-008` | `must` | Read settings once at startup into a typed struct, validate them, and fail startup with the name of the invalid setting before the service listens. | A bad setting stops the rollout and doesn't surface as a runtime error. | Pull request review |
| `go-service-009` | `should` | Read each secret from a file named by a setting, and don't log or return a secret in an error. | A secret stays out of the process environment, logs, and error responses. | Pull request review |

## How it's checked

Reviewers check each rule against the changed service code and cite the rule ID in a finding. Every rule names pull request review because no automated check covers a service lifecycle yet.
The service's tests should cover each rule: a request to `/healthz` and `/readyz`, a signal stop that returns 0, and an invalid setting that fails startup. The shared Go lints in the [Go standard](go.md) apply to a service as they do to any Go module.

For logging, metrics, and traces, follow the observability standard. For secrets, authentication, and request validation, follow the security standard. For the shape of payloads, follow the data format standard. This standard sets only the service's lifecycle and HTTP boundary.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Go boundaries standard](go-boundaries.md)
- [Configuration standard](configuration.md)
- [Repository instructions](../../AGENTS.md)
