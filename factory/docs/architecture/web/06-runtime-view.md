---
type: Architecture Overview
title: Runtime view
description: How a request moves through the web app, with and without a session.
tags: [architecture, web]
status: draft
---

# 6. Runtime view

## A visitor with a session

1. The browser requests `/` with the `__Host-session` cookie.
2. Traefik matches no prefix and forwards the request to the web server on port 3000.
3. The session gate opens the cookie and finds a live session.
4. The page renderer asks the API client for the page data. The client calls `/api` with the session.
5. The renderer builds the page and the server returns it with status 200.

## A visitor without a session

1. The browser requests `/` with no cookie, or one that fails to open.
2. The session gate finds no live session.
3. The server answers with a redirect to `/auth`. It makes no API call and returns no page data.
4. The auth service signs the visitor in and sets a new cookie.

## The API is down

The API client gets an error or a timeout. The renderer returns a page that says the data is unavailable, with status 503. The session gate and the redirect still work.
