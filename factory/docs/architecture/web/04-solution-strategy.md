---
type: Architecture Overview
title: Solution strategy
description: The decisions that give the web app its shape.
tags: [architecture, web]
status: draft
---

# 4. Solution strategy

| Goal | Approach |
| --- | --- |
| Read-only first | Render each page from API calls. Keep no state beyond the request. |
| One sign-in | Redirect to the auth service and read its cookie. Do not build a second login. |
| One origin | Serve under the root of the host and leave `/api`, `/auth`, and `/events` to their services. |
| Isolation | Run the web server as its own service with its own port and health checks. |
| Simplicity | Call the API through one generated client, so a contract change shows up as a compile error. |

The strategy rests on three rules. The session gate runs before any page renderer. The API client is the only component that calls another service. A renderer never reads the cookie directly.
