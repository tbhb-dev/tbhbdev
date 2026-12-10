---
type: Architecture Overview
title: Constraints
description: The repository, routing, and session rules that bound the web app.
tags: [architecture, web]
status: draft
---

# 2. Constraints

## Repository rules

- The web app belongs in `factory/`. It may import `lib/` and other `factory/` packages. A product can't depend on it.
- Bazel builds and tests it. A test can't use the network.
- The Apache-2.0 license header and `REUSE.toml` rules apply to each file.

## Routing

Traefik routes by host and path prefix. The router named `web` has no prefix and the lowest priority, so it takes every path that `/api`, `/events`, or `/auth` doesn't claim. The web server must never serve those three prefixes. Traefik forwards to port 3000.

| Router | Prefix | Backend port |
| --- | --- | --- |
| `web` | none | 3000 |
| `api` | `/api` | 8000 |
| `events` | `/events` | 8000 |
| `auth` | `/auth` | 8000 |

## Sessions

The `factory/auth` module seals the session into the `__Host-session` cookie with `Secure`, `HttpOnly`, `SameSite=Lax`, and no `Domain`. The web app opens that cookie with `session.Open`. It never sets a cookie with a `Domain` attribute, and `session.ParseSetCookie` refuses one.

## Operations

Traefik ends HTTPS on port 8443. The web server speaks plain HTTP on the internal network. It trusts no request header that a client can set.
