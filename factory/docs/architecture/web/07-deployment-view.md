---
type: Architecture Overview
title: Deployment view
description: Where the web server runs and how traffic reaches it.
tags: [architecture, web]
status: draft
---

# 7. Deployment view

The web server runs as one container named `web` on the same Compose network as Traefik, the API, the auth service, and the events service. Traefik listens on port 8443 with TLS and sends the web server plain HTTP on port 3000.

| Node | Runs | Port |
| --- | --- | --- |
| Traefik | TLS and routing | 8443 |
| `web` | The web server | 3000 |
| `api` | The factory API | 8000 |
| `auth` | The auth service | 8000 |
| `events` | The events service | 8000 |

The web container needs the session key file that the auth service uses, mounted read-only. It needs no other secret. A container image and a Compose file for `web` do not exist yet. They arrive with the first code change.
