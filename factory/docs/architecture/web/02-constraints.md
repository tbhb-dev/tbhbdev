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

| Module | Constraint |
| --- | --- |
| `factory/api` | The OpenAPI file `openapi/api.yaml` defines the endpoints. The web app calls the endpoints listed there. |
| `factory/auth` | `session.Seal` and `session.Open` define the session format. `session.Cookie` builds the `__Host-session` cookie with `Secure`, `HttpOnly`, `SameSite=Lax`, and an empty Domain. |
| `lib/design` | Tokens come from the design system packages. Pages don't copy their values. |

## Open items

Nobody has picked the browser framework, the bundler, or the Bazel rules for the frontend. The maintainers of `factory/` resolve them in an architecture decision before the first code merges.
