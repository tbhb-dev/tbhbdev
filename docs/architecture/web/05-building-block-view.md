---
type: Architecture Overview
title: Building block view
description: The planned components of the web server and the calls between them.
tags: [architecture, web]
status: draft
---

# 5. Building block view

## Level 1: the web app

The web app is one system with one C4 container, the web server. It has no database. The [workspace](workspace.dsl) defines the model and the views `WebContext`, `WebContainers`, and `WebComponents`.

## Level 2: the web server

| Component | Status | Responsibility |
| --- | --- | --- |
| Page renderer | Planned | Builds each page from API data and returns the response. |
| session gate | Planned | Opens the session cookie with `factory/auth/session`. A visitor without a valid sign-in session goes to sign-in. |
| API client | Planned | Calls the factory API with the visitor's sign-in session and returns typed results. |

## Allowed calls

- The page renderer calls the session gate and the API client.
- The session gate redirects to the auth service.
- The API client calls the factory API.
- No component calls the events service.
