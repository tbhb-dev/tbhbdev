---
description: The Stop hook that asks unfinished builds and reviews to continue in agent exec runs.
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
title: Run stop hook
type: Reference
---

# Run stop hook

`run-stop-hook <claude|codex|antigravity>` is a Stop hook for `agent exec`. It asks unfinished builds and reviews to continue. After three blocks it allows the run to stop and records the reason in the run log. It exits immediately in interactive sessions.
