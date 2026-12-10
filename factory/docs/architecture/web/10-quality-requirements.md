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
| Safety | A request has no cookie, a forged cookie, or an expired cookie. | The server answers with a redirect and returns no page data. A test covers each case. |
| Isolation | The web container stops. | `/api/v1/version`, `/auth`, and `/events` still answer through Traefik. |
| Simplicity | A maintainer adds a page. | The change touches the renderer and the API client, and no routing file. |
| Privacy | A request carries a cookie. | No log line contains the cookie value. |
| Contract | The API contract changes. | The generated client fails to compile until the page code matches. |

None of these checks exists yet, because the app has no code. Each scenario becomes a test in the change that adds the matching component.
