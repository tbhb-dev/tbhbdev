---
description: The GitHub command-line tool wrapper on PATH that budgets agent sessions' calls.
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
title: GitHub command-line tool shim
type: Reference
---

# GitHub command-line tool shim

`gh-shim` is the `gh` that agent sessions find first on PATH.
It budgets their `gh` calls as a backstop.
