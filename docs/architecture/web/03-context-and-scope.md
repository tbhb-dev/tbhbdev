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
| Traefik | Ends HTTPS and routes requests. | Forwards requests over HTTP. |
| Factory API | Source of page data. | HTTP calls under `/api`. |
| Auth service | Signs visitors in and seals the sign-in session. | Redirects under `/auth`. |
| Events service | Receives GitHub events. | None. The web app doesn't call it. |

## Technical context

The browser talks to Traefik alone. Traefik sends the request to the web server when no other prefix matches. The web server calls the API on the internal network with the visitor's session cookie. It redirects the browser to `/auth` when the cookie is missing or invalid.

## Scope

In scope are page rendering, the sign-in session check, and the API client. Sign-in belongs to the auth service. Event intake belongs to the events service. Storage belongs to the API.
