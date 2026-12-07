---
description: The Claude Code hook that blocks sign-off and co-author trailers.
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
title: State guard
type: Reference
---

# State guard

`state-guard` is a Claude Code hook that blocks a `git commit` that adds a sign-off or co-author trailer.
On SessionStart it prints the configured `[harness] rule`, if present.
