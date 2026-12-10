---
type: Architecture Overview
title: Architecture decisions
description: The decisions behind the web app, with their reasons.
tags: [architecture, web]
status: draft
---

# 9. Architecture decisions

## The web app is a separate service

Decision: the web app runs apart from the API. Reason: the API contract is OpenAPI and serves machines, and pages change on a different schedule. A web failure must not take the API down. The cost is one more container.

## The web app reads through the API

Decision: the web server calls the API and holds no database connection. Reason: the API is the one place that checks access to data. The cost is one extra hop per page.

## Sign-in belongs to the auth service

Decision: the web app redirects to `/auth` and reads the sealed cookie. Reason: one sign-in flow is easier to audit than two. The cost is a dependency on the auth service for every new session.

## The web router is the catch-all

Decision: the web router has no prefix and the lowest priority. Reason: new pages need no routing change. The cost is that the web server must answer unknown paths with a clean 404.
