---
description: The SessionStart hook that reports the host, its role, and the top commands.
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
title: Session context
type: Reference
---

# Session context

`session-context` is a Claude Code SessionStart hook that reports the host, its role, the other hosts, the local time, and a reminder to use `tbhbdev` for GitHub writes, with the top commands (`pr create|check`, `pr ready`, `pr close`, `merge`, `review draft`, `agent launch`) and their arguments.
See [Review drafts](../review-drafts.md) for the review commands that write to GitHub.
