---
type: Architecture Overview
title: Risks and technical debt
description: The temporary Python quota bridge, how it fails, how the Go repository reader refuses, and when the bridge retires.
tags: [architecture, go, python, risk]
status: draft
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    at: "2026-12-10T21:57:18Z"
---

# 11. Risks and technical debt

<!-- cspell:words githubrepo -->

## Python quota bridge

A Go repository reader that has no budget of its own calls an injected `reserve` function before each request. Callers wire that function to the Python `tbhbdev gh-shim`, which keeps the agent GitHub call budget in its state directory. The bridge is these Python commands:

| Command | What it does |
| --- | --- |
| `tbhbdev quota-protocol` | Prints the protocol version, which is `1`, and leaves the state files alone. It exits 2 with a usage line when it receives arguments. |
| `tbhbdev gh-shim --reserve-only` | Reads a JSON request from standard input, reserves one slot against the session's budget without running `gh`, and exits. |

Requests are JSON objects with the whole numbers `hourly_limit` and `core_floor`, plus a non-empty string origin for each: `hourly_limit_origin` and `core_floor_origin`. Between the two, the shim enforces the stricter of the operator's `[gh_budget]` table and the request, which is the lower limit and the higher floor. When both values agree, the enforced origin lists both sources.

This bridge is debt. Reservations start a Python process each, and the sides agree through protocol version `1` alone. If Python is missing, the Go command can't enforce a budget.

## Failure modes

A reservation that succeeds exits 0. Each refusal prints one line to standard error and fails the reservation. The Go adapter wraps that failure as `github: reserve: ...` and skips the request.

| Condition | Result |
| --- | --- |
| The root session used its `hourly_limit` of calls in the past hour. | Exit 1. The refused call doesn't count. |
| The account's core REST quota is under `core_floor`. | Exit 1. |
| The `rate_limit` sample fails or returns an answer the shim can't parse. | The reservation succeeds without the floor check, and the next sample is due after a minute. |
| The request on standard input isn't a JSON object, or a field is missing, mistyped, or negative. | Exit 1 with an `invalid quota payload` line. |
| The shim can't read the config file or write the state directory. | Exit 1 with the path and error. |
| No `gh` on `PATH` besides the shim. | Exit 127, because the sample needs a real `gh`. |
| The process has no agent session markers. | Exit 0 without counting. |
| `--reserve-only` gets extra arguments. | Exit 2 with a usage line. |

The budget guards against accidents and doesn't act as a security boundary. The Go adapter makes one reservation per request, so a caller that sends another request after a redirect or a failure spends another slot. Requests from a caller that skips the bridge never count against the budget.

## Repository reader refusals

The refusal cases of `factory/cli/internal/adapters/githubrepo` and its fixtures in `githubrepo_test.go` are the contract a caller sees. Each status fixture reserves once and sends once. A fixture that fails earlier never sends a request.

| Fixture | Error | Requests sent | Reservations |
| --- | --- | ---: | ---: |
| `401` | `ErrUnauthorized` | 1 | 1 |
| `403` | `ErrForbidden` | 1 | 1 |
| `404` | `ErrNotFound` | 1 | 1 |
| `redirect` | `ErrUnexpected` | 1 | 1 |
| `truncated json` | `ErrMalformed` | 1 | 1 |
| Reservation fails | The reservation error | 0 | 1 |
| Token fetch fails | The token error | 0 | 1 |
| Expired deadline | `context.DeadlineExceeded` | 0 | 0 |
| Untrusted certificate | An error from Transport Layer Security | 0 | 1 |

The client sends to the origin given to `New` and accepts certificates from the pool the caller supplies. A redirect ends the call without a second request. `New` returns `ErrUnpinned` for a nil pool or an origin that isn't an `https` URL.

The shim has no release call, so a reservation is final when its request fails, even on an untrusted certificate.

## Retirement

Retire the bridge when the Go side reserves in the same state directory without Python and no caller uses `quota-protocol` or `--reserve-only`. Until then, change the request fields or the exit codes with a new protocol version. A Go caller that reads the version can then refuse a bridge it doesn't understand.
