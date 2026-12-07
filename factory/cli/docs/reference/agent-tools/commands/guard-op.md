---
description: The token and account flag that shell calls and proposed writes need.
generated:
  - role: generated
    harness: claude-code:2.1.330
    model: anthropic:claude-sonnet-5-5
    effort: high
    surface: sdk-cli
    session: sha-256-64:65da3a3def62ec58
    at: "2026-12-01T18:07:50Z"
status: stable
tags: [agent-tools]
title: Guard op
type: Reference
---

# Guard op

`guard-op` refuses `op` calls that go through the 1Password app.
A call passes only when the environment holds the 1Password service account token variable. A Connect host and token pair also passes.
It also requires the configured `[op] account` flag on shell calls and proposed writes in every directory.
`PreToolUse` covers Claude `Bash` and `Write|Edit|MultiEdit|NotebookEdit`, Codex `Bash`/`shell`/`apply_patch` and Antigravity `run_command`/edit tools.
The guard scans shell files, Markdown shell fences, Python command expressions, and YAML command fields.
It allows unrelated edits to existing offenders.
`OP_ACCOUNT` alone doesn't pass the guard.
The module docstring lists the allowed command forms that the scanner misses.
Check the Codex `apply_patch` PreToolUse matcher live after install.
Its behavior remains unverified against Codex's documentation.
