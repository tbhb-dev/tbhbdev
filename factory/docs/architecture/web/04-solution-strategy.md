---
type: Architecture Overview
title: Solution strategy
description: The decisions that shape the web app and the quality goals each one serves.
tags: [architecture, web]
status: draft
---

# 4. Solution strategy

## Strategy

| Decision | Serves |
| --- | --- |
| The web server owns the session and the frontend never reads the cookie. | Safety |
| The frontend calls the factory API through one client. | Clarity |
| Pages take styling from design tokens. | Reuse |
| The contract in `factory/api/openapi/api.yaml` comes first. A page that needs new data waits for an endpoint. | Clarity |

## Status

All four decisions are design only. The first one rests on `factory/auth/session`, which exists. The other three have no code.
