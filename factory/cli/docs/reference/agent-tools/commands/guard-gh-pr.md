---
description: The hook that blocks raw GitHub command-line tool writes and names the tbhbdev command to run instead.
generated:
  - role: generated
    harness: claude-code:2.1.346
    model: anthropic:claude-sonnet-5-6
    effort: high
    surface: sdk-cli
    session: sha-256-64:7557be11c6548ab0
    at: "2026-12-23T20:20:00Z"
status: stable
tags: [agent-tools]
title: Guard GitHub pull request writes
type: Reference
---

# Guard GitHub pull request writes

`guard-gh-pr` is a PreToolUse hook that blocks `gh pr create`, `gh pr edit`, `gh pr merge`, `gh pr ready`, `gh pr close`, `gh issue close`, `gh run rerun`, `gh run cancel` and a `gh api` DELETE of a branch ref.
It starts its denial with `tbhbdev hint:`, names the `tbhbdev` command to run instead, and ends with a pointer to `tbhbdev --help`.
The hook applies in a checkout whose push origin is a tbhb-dev repository, and in every agent run, whatever its origin.
