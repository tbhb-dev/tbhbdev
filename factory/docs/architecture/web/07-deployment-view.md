---
type: Architecture Overview
title: Deployment view
description: Where the web app would run.
tags: [architecture, web]
status: draft
---

# 7. Deployment view

## Status

No deployment exists. The web app has no image, no host, and no Compose file.

## Constraints from other modules

The `__Host-session` cookie needs HTTPS and a single host name, because it carries no Domain attribute. Any deployment serves the pages and the session from one origin.

The host, the proxy, and the secret file for the session key are open items. The owners of `factory/` resolve them when the first code lands.
