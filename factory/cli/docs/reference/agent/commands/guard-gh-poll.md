---
description: The hook that blocks GitHub polling, force pushes and git hook bypasses.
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
title: Guard GitHub polling
type: Reference
---

# Guard GitHub polling

`guard-gh-poll` is a PreToolUse hook that blocks GitHub polling and unsetting the 1Password service account token's variable.
It allows `gh run list --limit 1` and a list endpoint with `per_page=1`.

`guard-gh-poll` also denies git hook bypasses: `git -c core.hooksPath`, writing `core.hooksPath` and `--no-verify`.
Reads of the key pass.
