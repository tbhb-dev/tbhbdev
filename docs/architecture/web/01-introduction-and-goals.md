---
type: Architecture Overview
title: Introduction and goals
description: The purpose, users, and quality goals of the planned web app.
tags: [architecture, web]
status: draft
---

# 1. Introduction and goals

## Summary

The web app is the browser front end of the factory, and the code for it doesn't exist yet. Traefik already routes the root of the factory domain to a service named `web` on port 3000, which is the slot for this app. These pages set out the intended design for the first code change to follow.

The [root workspace](../../../factory/docs/architecture/factory/workspace.dsl) defines the contributor role. The [web workspace](workspace.dsl) extends it with the web app and its planned components, and adds the services around them.

## Users

- Contributors open pages in a browser to see factory state.
- Maintainers change the app and review those changes.

## Goals

| Goal | Meaning |
| --- | --- |
| Read-only first | The first pages show data that the factory API already serves. The app has no database. |
| One sign-in | A visitor signs in once through the auth service. The web app never handles passwords. |
| One origin | Pages, API calls, and sign-in share one host. The session cookie works without a `Domain` attribute. |

## Quality goals

| Goal | Scenario |
| --- | --- |
| Safety | A request without a valid session cookie gets a redirect to sign-in and no page data. |
| Isolation | The web server fails and `/api`, `/auth`, and `/events` keep working. |
| Simplicity | A new page needs a renderer and an API call. Routing stays the same. |
