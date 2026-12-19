---
description: The 1Password account flag that shell calls and proposed writes need.
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.3-astra
    effort: medium
    surface: exec
    session: sha-256-64:673be75dc103e4b5
    at: "2026-12-19T22:12:53Z"
status: stable
tags: [agent-tools]
title: Guard op
type: Reference
---

# Guard op

With a service account token or a Connect host and token pair, `guard-op` checks the account flag. Generated argument lists can supply the value at runtime.

Without a token, the guard allows the 1Password app to manage Connect tokens, grant or revoke Connect vault access, and list or inspect Connect servers. It also allows vault creation, inspection and listing, user and group access grants, revocations and lists, and item creation, editing, inspection and listing.
App calls need a literal `--account` value matching the configured account. Each named vault must start with `host-`, `ops-`, `github-` or `afakt-`. Item commands require `--vault`.
The guard blocks `--reveal`, one-time passwords, JSON item details and field selectors other than `--fields type=reference`.
Each app authorization appends the time, command arguments with values redacted, and working directory to `~/.local/state/tbhb/guard/op-admin.jsonl`. If the guard cannot write the record, it refuses the call.

The guard requires the configured `[op] account` flag on shell calls and proposed writes in every directory.
`PreToolUse` covers Claude `Bash` and `Write|Edit|MultiEdit|NotebookEdit`, Codex `Bash`/`shell`/`apply_patch` and Antigravity `run_command`/edit tools.
The guard scans shell files, Markdown shell fences, Python command expressions, and YAML command fields.
It allows unrelated edits to existing offenders.
`OP_ACCOUNT` alone doesn't pass the guard.
The module docstring lists the allowed command forms that the scanner misses.
Check the Codex `apply_patch` PreToolUse matcher live after install.
Its behavior remains unverified against Codex's documentation.
