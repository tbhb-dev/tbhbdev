---
type: Architecture Overview
title: Risks and technical debt
description: The known risks of the planned web app and how each one is handled.
tags: [architecture, web]
status: draft
---

# 11. Risks and technical debt

| Risk | Effect | Handling |
| --- | --- | --- |
| The framework is not chosen. | Component names in the workspace may change. | Pick it in the first code change and update pages 4, 5, and 7. |
| The auth service has no sign-in flow on main. | The session gate has nothing to redirect to. | Build the sign-in flow before the first page that needs a session. |
| The web server answers every unclaimed path. | A mistyped API path returns a web page, not an API error. | Return a plain 404 for unknown paths and keep the API prefix list in sync with Traefik. |
| Session keys rotate. | A stale key file logs every visitor out. | Follow the auth module's rotation rule and mount the same file for both services. |

## Debt

The workspace has no committed exports. When the diagrams matter for review, commit the JSON and the images and enable the freshness tests.
