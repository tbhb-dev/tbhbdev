---
type: Architecture Overview
title: Solution strategy
description: The decisions behind the web app and the quality goal each one serves.
tags: [architecture, web]
status: draft
---

# 4. Solution strategy

## Strategy

| Decision | Serves |
| --- | --- |
| The web server seals and opens the session while the frontend stays away from the cookie. | Safety |
| The frontend calls the factory API through one client. | Clarity |
| Pages take their styling from design tokens. | Reuse |
| The contract in `factory/api/openapi/api.yaml` comes first. A page that needs new data waits for an endpoint. | Clarity |

## Status

All four decisions are design. The first rests on `factory/auth/session`, which exists. The other three have no code.
