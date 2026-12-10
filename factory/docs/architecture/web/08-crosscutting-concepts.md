---
type: Architecture Overview
title: Cross-cutting concepts
description: The session, error, and logging rules that all pages share.
tags: [architecture, web]
status: draft
---

# 8. Cross-cutting concepts

## Session

The session gate runs first on each page route. The web app opens the cookie and never writes it. Key rotation follows the auth module: add a new first key and keep the old keys listed until old cookies expire.

## Errors

A failed API call maps to a page with the status of the failure. A 401 redirects to sign-in, a 404 shows not found, and any other failure shows 503. The page never shows an upstream error body.

## Logging

The server logs one line per request with the method, path, status, and duration. It never logs a cookie value, a query string, or a response body.

## Health

The server serves `/healthz` for liveness and `/readyz` for readiness, like the API and the events service.
