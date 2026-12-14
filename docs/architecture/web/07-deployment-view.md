---
type: Architecture Overview
title: Deployment view
description: Where the web server runs and how traffic reaches it.
tags: [architecture, web]
status: draft
---

# 7. Deployment view

The web server runs as one container named `web` on the same Compose network as Traefik, the API, the auth service, and the events service. In production, browsers use the `factory` name in `tbhb.cloud`. Traefik listens on port 8443 over HTTPS and sends the web server plain HTTP on port 3000.

| Node | Runs | Port |
| --- | --- | --- |
| Traefik | HTTPS and routing | 8443 |
| `web` | The web server | 3000 |
| `api` | The factory API | 8000 |
| `auth` | The auth service | 8000 |
| `events` | The events service | 8000 |

The web container mounts the key file that the auth service uses for the sign-in session, read-only. Other secrets stay outside the container. A container image and a Compose file for `web` don't exist yet. They arrive with the first code change.
