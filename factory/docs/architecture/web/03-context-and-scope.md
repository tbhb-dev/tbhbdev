---
type: Architecture Overview
title: Context and scope
description: The people and services around the web app and the interfaces between them.
tags: [architecture, web]
status: draft
---

# 3. Context and scope

## Business context

| Neighbor | Role | Exchange |
| --- | --- | --- |
| Contributor | Reads pages. | HTTPS requests and HTML responses. |
| Traefik | Terminates TLS and routes. | Forwards requests over HTTP. |
| Factory API | Source of page data. | HTTP calls under `/api`. |
| Auth service | Signs visitors in and seals the session. | Redirects under `/auth`. |
| Events service | Receives GitHub events. | None. The web app does not call it. |

## Technical context

The browser talks only to Traefik. Traefik sends the request to the web server when no other prefix matches. The web server calls the API through the internal network with the visitor's session cookie. It redirects the browser to `/auth` when the cookie is missing or invalid.

## Scope

In scope: page rendering, the session check, and the API client. Out of scope: sign-in, event intake, and any storage. Those belong to the auth service, the events service, and the API.
