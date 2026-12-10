---
type: Architecture Overview
title: Runtime view
description: How a page request moves through the web app.
tags: [architecture, web]
status: draft
---

# 6. Runtime view

## Open a page

1. A contributor requests a page, and the browser sends the `__Host-session` cookie if one exists.
2. The web server opens the cookie with `session.Open`. A cookie that fails to open counts as no session.
3. With no session, the server returns a sign-in page. A valid session gets the requested page.
4. Next, the page requests the endpoint it needs from the factory API.
5. Finally, the page renders the response with the design tokens.

This flow is a design. Step 2 uses code that exists in `factory/auth`. Nobody has chosen the sign-in method.
