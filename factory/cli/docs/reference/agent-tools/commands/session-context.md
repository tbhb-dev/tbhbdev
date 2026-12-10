---
description: The SessionStart hook that reports the host, its role, and the top commands.
generated:
  - role: generated
    harness: claude-code:2.1.319
    model: anthropic:claude-sonnet-5-5
    effort: high
    surface: sdk-cli
    session: sha-256-64:e23dce32b8825437
    at: "2026-11-26T03:16:54Z"
status: stable
tags: [agent-tools]
title: Session context
type: Reference
---

# Session context

`session-context` is a Claude Code SessionStart hook that reports the host, its role, the other hosts, the local time, and a reminder to use `tbhbdev` for GitHub writes, with the top commands (`pr create|check`, `pr ready`, `pr close`, `merge`, `review draft`, `agent launch`) and their arguments.
See [Review drafts](../review-drafts.md) for the review commands that write to GitHub.

## Standing crons and subscriptions

A restart drops the session's crons and PR subscriptions.
The user config key `[harness] standing_file` names a TOML file that lists them:

```toml
[[cron]]
schedule = "*/30 * * * *"
prompt = "check the queue"

[[subscription]]
pr = 7
event = "ready"
```

For each entry the hook prints one line that tells the session to recreate it.
The hook recreates nothing itself.
A subscription accepts only the `opened`, `closed` and `ready` events.
The hook skips any other event and names it in a line.
The hook always exits 0.
If the key is unset or the file doesn't exist, the output has no standing lines.
