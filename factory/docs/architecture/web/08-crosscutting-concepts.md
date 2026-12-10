---
type: Architecture Overview
title: Cross-cutting concepts
description: The session, error, and logging rules that every page shares.
tags: [architecture, web]
status: draft
---

# 8. Cross-cutting concepts

## Session

Every page route runs the session gate first. The web app opens the cookie and never writes it. Key rotation follows the auth module: it adds a new first key and keeps the old keys listed until old cookies expire.

## Errors

A failed API call maps to a page with the status of the failure: 401 redirects to sign-in, 404 shows not found, and any other failure shows 503. A page never shows an upstream error body.

## Logging

The server logs one line per request with the method, path, status, and duration. It never logs a cookie value, a query string, or a response body.

## Health

The server answers `/healthz` for liveness and `/readyz` for readiness, as the API and the events service do.
