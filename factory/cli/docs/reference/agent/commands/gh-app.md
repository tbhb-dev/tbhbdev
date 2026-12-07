---
description: GitHub App installation tokens read through Connect.
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    effort: high
    surface: exec
    session: sha-256-64:5791e98cf8338ef1
    at: "2026-12-07T13:33:40Z"
status: stable
tags: [agent]
title: GitHub installation token
type: Reference
---

# GitHub installation token

`gh-app` requests a GitHub App installation token, reading the App's id and RSA key through Connect, and keeps it under `$XDG_STATE_HOME/gh-app/VAULT/APP`.
`--permissions NAME:read,NAME:write` narrows the token to those permissions, such as `contents:read`, and keeps it in its own directory, so a narrowed token and a full one never replace each other.
The command serves a cached token with more than ten minutes left, even during a cooldown, and a cooldown refuses any other request.
Only a 404 sends the installation lookup from the repository to its owner.
The command syncs each file to disk before it replaces the old one.
