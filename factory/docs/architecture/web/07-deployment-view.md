---
type: Architecture Overview
title: Deployment view
description: Where the web app would run.
tags: [architecture, web]
status: draft
---

# 7. Deployment view

## Status

The web app has no image, host, or Compose file.

## Constraints from other modules

The `__Host-session` cookie needs HTTPS and one host name, because the cookie has no Domain attribute. A deployment serves the pages and the session from the same origin.

The host, the proxy, and the secret file for the session key are open items. The maintainers of `factory/` resolve them when the first code merges.
