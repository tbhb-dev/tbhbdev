---
description: The hook that blocks GitHub commands when GH_CONFIG_DIR is unset or empty.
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
title: Guard GitHub config dir
type: Reference
---

# Guard GitHub config dir

`guard-gh-config-dir` is a PreToolUse hook that blocks `gh` commands when `GH_CONFIG_DIR` is unset or empty in the hook's environment.
It scans the command string without running `gh` and accepts any nonempty value.
