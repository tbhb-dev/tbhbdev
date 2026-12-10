---
type: Architecture Overview
title: Quality requirements
description: The scenarios that measure the web app's quality goals.
tags: [architecture, web]
status: draft
---

# 10. Quality requirements

| Goal | Scenario | Measure |
| --- | --- | --- |
| Safety | A request has a missing, forged, or expired cookie. | The server redirects and returns no page data. A test covers each case. |
| Isolation | The web container stops. | `/api/v1/version`, `/auth`, and `/events` still respond through Traefik. |
| Simplicity | A maintainer adds a page. | The change touches the renderer and the API client, and no routing file. |
| Privacy | A request arrives with a cookie. | No log line contains the cookie value. |
| Contract | The API contract changes. | The generated client fails to compile until the page code matches. |

The app has no code yet, so none of these checks exists. Each scenario becomes a test in the change that adds the matching component.
