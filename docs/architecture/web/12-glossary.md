---
type: Architecture Overview
title: Glossary
description: The terms the web architecture pages use.
tags: [architecture, web]
status: draft
---

# 12. Glossary

| Term | Meaning |
| --- | --- |
| Web app | The planned browser front end of the factory. |
| Web server | The one C4 container of the web app. It listens on port 3000. |
| Sign-in session | The sealed record that the auth service issues after sign-in. |
| Session cookie | The `__Host-session` cookie that stores the sign-in session. |
| session gate | The component that opens the cookie before any page renders. |
| Catch-all | The Traefik router with no path prefix and the lowest priority. |
| Factory API | The HTTP service under `/api` that the OpenAPI contract describes. |
| Page renderer | The component that builds a page from API data. |
