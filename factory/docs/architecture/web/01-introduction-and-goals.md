---
type: Architecture Overview
title: Introduction and goals
description: What the web app is for, who uses it, and the goals that shape it.
tags: [architecture, web]
status: draft
---

# 1. Introduction and goals

## Summary

The web app is the browser front end of the factory. It is planned and has no code on main yet. Traefik already routes the root of the factory domain to a service named `web` on port 3000, which is the slot this app fills. This architecture records the intended design so the first code change has a contract to follow.

The [root workspace](../factory/workspace.dsl) defines the contributor role. The [web workspace](workspace.dsl) extends it with the web app, its neighbors, and its planned components.

## Users

- Contributors open pages in a browser to see factory state.
- Maintainers change the app and review those changes.

## Goals

| Goal | Meaning |
| --- | --- |
| Read-only first | The first pages show data that the factory API already serves. The app has no database of its own. |
| One sign-in | A visitor signs in once through the auth service. The web app never handles passwords. |
| One origin | Pages, API calls, and sign-in share one host, so the session cookie needs no `Domain` attribute. |

## Quality goals

| Goal | Scenario |
| --- | --- |
| Safety | A request without a valid session cookie gets a redirect to sign-in and no page data. |
| Isolation | The web server fails and `/api`, `/auth`, and `/events` keep answering. |
| Simplicity | A new page needs a renderer and an API call, with no change to routing. |
