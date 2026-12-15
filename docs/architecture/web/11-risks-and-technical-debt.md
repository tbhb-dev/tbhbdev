---
type: Architecture Overview
title: Risks and technical debt
description: The known risks of the planned web app and how to handle each one.
tags: [architecture, web]
status: draft
---

# 11. Risks and technical debt

| Risk | Effect | Mitigation |
| --- | --- | --- |
| The framework is undecided. | Component names in the workspace may change. | Pick it in the first code change and update pages 4, 5, and 7. |
| The auth service has no sign-in flow on main. | The session gate has no sign-in page to redirect to. | Build the sign-in flow before the first page that needs a sign-in session. |
| The web router matches every unclaimed path. | A mistyped API path returns a web page instead of an API error. | Return a plain 404 for unknown paths and keep the prefix list in sync with Traefik. |
| Sign-in session keys rotate. | If the key file goes stale, every visitor must sign in again. | Follow the auth module's rotation rule and mount the same file for both services. |

## Debt

The workspace has no committed exports. When reviewers need the diagrams, commit the JSON and images and enable the freshness tests.
