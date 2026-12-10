---
type: Architecture Overview
title: Cross-cutting concepts
description: The session and styling rules that every page of the web app follows.
tags: [architecture, web]
status: draft
---

# 8. Cross-cutting concepts

## Sessions

`factory/auth/session` seals a session under the first key of a secret file of `id:hex` lines and opens it under any listed key. To rotate a key, add a new first line. `session.ParseSetCookie` refuses any cookie that has a Domain attribute.

## Styling

Pages use the tokens from `lib/design` and copy no values from them.

## Errors

A page shows a failed API call as an error state and keeps the response status. No error handling code exists yet.
