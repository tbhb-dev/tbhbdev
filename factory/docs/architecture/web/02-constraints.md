---
type: Architecture Overview
title: Constraints
description: The repository, routing, and session rules that bound the web app.
tags: [architecture, web]
status: draft
---

# 2. Constraints

## Repository rules

- The web app lives in `factory/` and may import `lib/` and other `factory/` packages. A product must not depend on it.
- Bazel builds and tests it. A target that needs a network at test time is not allowed.
- The Apache-2.0 license header and `REUSE.toml` rules apply to every file.

## Routing

Traefik routes by host and path prefix. The router named `web` has no prefix and the lowest priority, so it answers every path that `/api`, `/events`, or `/auth` does not claim. The web server therefore must not serve those three prefixes. Traefik forwards to port 3000.

| Router | Prefix | Backend port |
| --- | --- | --- |
| `web` | none | 3000 |
| `api` | `/api` | 8000 |
| `events` | `/events` | 8000 |
| `auth` | `/auth` | 8000 |

## Sessions

The `factory/auth` module seals the session into the `__Host-session` cookie with `Secure`, `HttpOnly`, `SameSite=Lax`, and no `Domain`. The web app opens that cookie with `session.Open`. It never sets a cookie with a `Domain` attribute, and `session.ParseSetCookie` refuses one.

## Operations

Traefik terminates TLS on port 8443. The web server speaks plain HTTP on the internal network and trusts no header that a client can set.
