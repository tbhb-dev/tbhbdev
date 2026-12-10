---
type: Architecture Overview
title: Constraints
description: The repository rules and existing modules that bound the web app.
tags: [architecture, web]
status: draft
---

# 2. Constraints

## Repository rules

Only `factory/` packages depend on `factory/` internals. Products use `lib/` only. The web app is a factory project, so it may use `factory/api` and `factory/auth` and may use `lib/design`. `lib/` must not depend on the web app.

## Existing modules

| Module | Constraint it sets |
| --- | --- |
| `factory/api` | The OpenAPI file `openapi/api.yaml` defines the endpoints. The web app calls only endpoints listed there. |
| `factory/auth` | `session.Seal` and `session.Open` own the session format. `session.Cookie` builds the `__Host-session` cookie with `Secure`, `HttpOnly`, `SameSite=Lax`, and no Domain. |
| `lib/design` | Tokens come from the design system packages, not from copied values. |

## Open items

The browser framework, the bundler, and the Bazel rules for the frontend are not chosen. The owners of `factory/` resolve them in an architecture decision before code lands.
