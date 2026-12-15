---
type: Architecture Overview
title: Runtime view
description: How a request moves through the web app, when a sign-in session exists or is missing.
tags: [architecture, web]
status: draft
---

# 6. Runtime view

## A visitor with a sign-in session

1. The browser requests `/` with the `__Host-session` cookie.
2. Traefik matches no prefix and forwards the request to the web server on port 3000.
3. The session gate opens the cookie and finds a live sign-in session.
4. The page renderer requests the page data from the API client. The client calls `/api` with the sign-in session.
5. The renderer builds the page and the server returns it with status 200.

## A visitor without a sign-in session

1. The browser requests `/` without a cookie, or with one that fails to open.
2. The session gate finds a missing or invalid sign-in session.
3. The server redirects the browser to `/auth`. It skips the API call and returns no page data.
4. The auth service signs the visitor in and sets a new cookie.

## The API is down

The API client gets an error or a timeout. The renderer returns a page that says the data is unavailable, with status 503. The session gate and the redirect still work.
