---
type: Architecture Overview
title: Quality requirements
description: The quality scenarios for the web app.
tags: [architecture, web]
status: draft
---

# 10. Quality requirements

## Scenarios

| Quality | Scenario | Check |
| --- | --- | --- |
| Safety | A cookie with a Domain attribute arrives. The app treats the request as having no session. | The `session.ParseSetCookie` tests in `factory/auth/session` cover the rejection. |
| Safety | A cookie sealed under a retired key arrives after rotation. The app opens it while the key stays in the secret file. | The `session.Open` tests in `factory/auth/session`. |
| Clarity | A page reads an endpoint missing from the contract. The review rejects it. | Review of the page against `factory/api/openapi/api.yaml`. |

The first two checks cover the library. The web server has no tests yet.
