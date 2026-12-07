---
description: Peer-run brief skeletons and checks.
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
title: Brief
type: Reference
---

# Brief

`tbhbdev brief new RUN --repo OWNER/REPO` writes a peer-run brief skeleton to stdout, or to a file with `-o FILE`.
Fill its placeholders, then run `tbhbdev brief check FILE...` to check the completed brief.
Use `--branch` and `--base` to override the worktree defaults.
`--push --scan-command CMD` includes the required outgoing scan command supplied by the operator.
The command must be non-empty and contain no newline or backtick.
The check normalizes Unicode, whitespace and case before searching for forbidden instructions and removing fixed sentences in their generated sections.
It matches phrases by spelling and section placement.
Authors can add lines in Hard rules.
Use it to catch omissions and common mistakes.
Review the brief's intent separately.
