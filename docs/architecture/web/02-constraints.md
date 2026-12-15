---
type: Architecture Overview
title: Constraints
description: The repository, routing, and sign-in session rules that bound the web app.
tags: [architecture, web]
status: draft
---

# 2. Constraints

## Repository rules

- The web app belongs in `factory/`. It may import `lib/` and other `factory/` packages. A product can't depend on it.
- Bazel builds and tests it. A test can't use the network.
- The Apache-2.0 license header and `REUSE.toml` rules apply to each file.

## Routing

Traefik routes by host and path prefix. The router named `web` has no prefix and the lowest priority. It sends every unclaimed path to the web server on port 3000. The web server must never serve the prefixes assigned to other routers.

| Router | Prefix | Backend port |
| --- | --- | --- |
| `web` | none | 3000 |
| `frontend` | `/api/v1/` | 8080 |
| `api` | `/api` | 8000 |
| `events` | `/events` | 8000 |
| `auth` | `/auth` | 8000 |

The `frontend` router has higher priority than the broader `/api` route.

## Sign-in sessions

The `factory/auth` module seals the sign-in session into the `__Host-session` cookie with `Secure`, `HttpOnly`, `SameSite=Lax`, and no `Domain`. The web app opens that cookie with `session.Open`. It never sets a cookie with a `Domain` attribute, and `session.ParseSetCookie` refuses one.

## Operations

Traefik ends HTTPS on port 8443. The web server speaks plain HTTP on the internal network. It ignores request headers that a client can set.
