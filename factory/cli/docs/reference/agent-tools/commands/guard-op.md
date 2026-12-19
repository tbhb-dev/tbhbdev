---
description: The 1Password account flag that shell calls and proposed writes need.
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.3-astra
    effort: medium
    surface: exec
    session: sha-256-64:07dcce4c94879e2c
    at: "2026-12-19T23:01:07Z"
status: stable
tags: [agent-tools]
title: Guard op
type: Reference
---

# Guard op

With a service account token or a Connect host and token pair, `guard-op` checks the account flag. Generated argument lists can supply the value at runtime.

Without a token, the guard allows the 1Password app to list, edit or delete Connect tokens and grant or revoke Connect vault access. The guard blocks token creation because it prints the bearer token. It can list and inspect Connect servers. The guard allows vault and item creation, inspection, and listing. It also allows item edits and commands to grant, revoke, or list user and group access.
App calls need a literal `--account` value matching the configured account. Each vault name must start with `host-`, `ops-`, `github-` or `afakt-`. Item commands require `--vault` and an explicit `--format human-readable`.
The guard blocks `--reveal`, one-time passwords, JSON item details and field selectors other than `--fields type=reference`.
The guard checks proposed file changes without logging them. Each shell authorization through the app appends the time, command arguments with values redacted, and working directory to `~/.local/state/tbhb/guard/op-admin.jsonl`. If the guard can't write the record, it refuses the call.

The guard requires the configured `[op] account` flag on shell calls and proposed writes in every directory.
`PreToolUse` covers Claude `Bash` and `Write|Edit|MultiEdit|NotebookEdit`, Codex `Bash`/`shell`/`apply_patch` and Antigravity `run_command`/edit tools.
The guard scans shell files, Markdown shell fences, Python command expressions, and YAML command fields.
It allows unrelated edits to existing offenders.
`OP_ACCOUNT` alone doesn't pass the guard.
The module docstring lists the allowed command forms that the scanner misses.
Check the Codex `apply_patch` PreToolUse matcher live after install.
Its behavior remains unverified against Codex's documentation.
