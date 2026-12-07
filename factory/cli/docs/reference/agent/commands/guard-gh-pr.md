---
description: The hook that blocks raw GitHub command-line tool writes and names the tbhbdev command to run instead.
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
title: Guard GitHub pull request writes
type: Reference
---

# Guard GitHub pull request writes

`guard-gh-pr` is a PreToolUse hook that blocks `gh pr create`, `gh pr edit`, `gh pr merge`, `gh pr ready`, `gh pr close`, `gh issue close`, `gh run rerun` and a `gh api` DELETE of a branch ref.
It starts its denial with `tbhbdev hint:`, names the `tbhbdev` command to run instead, and ends with a pointer to `tbhbdev --help`.
