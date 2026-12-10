---
type: Architecture Overview
title: Cross-cutting concepts
description: The session and styling rules that every page of the web app follows.
tags: [architecture, web]
status: draft
---

# 8. Cross-cutting concepts

## Sessions

`factory/auth/session` seals a session under the first key of a secret file of `id:hex` lines and opens it under any listed key. To rotate a key, add a new first line. `session.ParseSetCookie` rejects any cookie that has a Domain attribute.

## Styling

Pages use the tokens from `lib/design` instead of copied values.

## Errors

A page shows a failed API call as an error state and keeps the response status. The web app has no error handling code yet.
