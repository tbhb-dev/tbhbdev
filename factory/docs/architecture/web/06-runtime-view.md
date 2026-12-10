---
type: Architecture Overview
title: Runtime view
description: How a contributor's page request moves through the web app.
tags: [architecture, web]
status: draft
---

# 6. Runtime view

## Open a page

1. The contributor requests a page. The browser sends the `__Host-session` cookie if one exists.
2. The web server opens the cookie with `session.Open`. A cookie that fails to open counts as no session.
3. With no session, the server answers with a sign-in page. With a session, it serves the page.
4. The page's API client requests the endpoint it needs from the factory API.
5. The page renders the response with the design tokens.

This flow is design only. Step 2 uses code that exists in `factory/auth`. The sign-in method is not chosen.
