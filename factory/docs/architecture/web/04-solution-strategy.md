---
type: Architecture Overview
title: Solution strategy
description: The decisions that set the structure of the web app.
tags: [architecture, web]
status: draft
---

# 4. Solution strategy

| Goal | Approach |
| --- | --- |
| Read-only first | Render each page from API calls. Keep no state beyond the request. |
| One sign-in | Redirect to the auth service and read its cookie. Build no second login. |
| One origin | Serve the root of the host. Leave `/api`, `/auth`, and `/events` to their services. |
| Isolation | Run the web server as its own service with its own port and health checks. |
| Simplicity | Call the API through one generated client. A contract change then fails the build. |

Three rules follow from the strategy. The session gate runs before any page renderer. The API client is the one component that calls another service. A renderer never reads the cookie directly.
