---
type: Architecture Overview
title: Architecture decisions
description: The decisions behind the web app, with their reasons.
tags: [architecture, web]
status: draft
---

# 9. Architecture decisions

## The web app is a separate service

The web app runs apart from the API. The API contract is OpenAPI and serves machines, and pages change on a different schedule. A web failure then leaves the API up. The deployment gains one container.

## The web app reads through the API

The web server calls the API and opens no database connection. The API is the one place that checks access to data. Each page takes one extra hop.

## Sign-in belongs to the auth service

The web app redirects to `/auth` and reads the sealed cookie. One sign-in flow is easier to audit than two. Every new session depends on the auth service.

## The web router is the catch-all

The web router has no prefix and the lowest priority. A new page needs no routing change. The web server must return a plain 404 for unknown paths.
